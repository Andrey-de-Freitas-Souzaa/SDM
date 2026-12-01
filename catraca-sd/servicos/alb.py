"""
ALB — simula o Application Load Balancer da AWS.

- Único ponto de entrada: o navegador (catraca / secretaria) só fala com ele.
- Roteamento por caminho: /api/acessos -> Acesso, /api/alunos -> Cadastro...
- Balanceamento round-robin entre as instâncias saudáveis (acesso-A e acesso-B).
- Health check a cada 1 s: instância que não responde sai do rodízio.
- Cria o trace id de cada requisição e guarda os eventos de rastreamento,
  que o painel web lê em /_trace.
- Também serve o painel web (pasta web/).
"""
import itertools
import logging
import threading
import time
import uuid
from collections import deque
from pathlib import Path

import requests
from flask import Flask, Response, g, jsonify, request, send_from_directory

from comum import rastreio
from config import HOST, SERVICOS, url

NO = "alb"
WEB = Path(__file__).resolve().parent.parent / "web"

# prefixo público -> (instâncias de destino, prefixo no serviço, descrição)
ROTAS = [
    ("/api/acessos", ["acesso-A", "acesso-B"], "/acessos", "serviço de Acesso"),
    ("/api/alunos", ["cadastro"], "/alunos", "serviço de Cadastro"),
    ("/api/mensalidades", ["financeiro"], "/mensalidades", "serviço Financeiro"),
    ("/api/ocupacao", ["registro"], "/ocupacao", "Registro de Passagens"),
    ("/api/passagens", ["registro"], "/passagens", "Registro de Passagens"),
    ("/api/notificacoes", ["notificacao"], "/notificacoes", "serviço de Notificação"),
]
ALVOS = [n for n in SERVICOS if n != NO]

app = Flask(NO, static_folder=None)

# ---------------- coletor de rastreamento ----------------
eventos = deque(maxlen=5000)
contador = itertools.count(1)
trava = threading.Lock()


def guardar(lote):
    with trava:
        for ev in lote:
            ev["id"] = next(contador)
            eventos.append(ev)


rastreio.configurar(NO, destino_local=guardar)


@app.post("/_trace")
def receber_trace():
    guardar(request.get_json())
    return ("", 204)


@app.get("/_trace")
def listar_trace():
    desde = int(request.args.get("desde", 0))
    with trava:
        return jsonify([e for e in eventos if e["id"] > desde])


# ---------------- health check ----------------
saude = {alvo: False for alvo in ALVOS}


def verificar_saude():
    sessao = requests.Session()
    while True:
        for alvo in ALVOS:
            try:
                saude[alvo] = sessao.get(url(alvo) + "/health", timeout=0.5).status_code == 200
            except requests.RequestException:
                saude[alvo] = False
        time.sleep(1)


threading.Thread(target=verificar_saude, daemon=True).start()
rodizio = {prefixo: itertools.count() for prefixo, *_ in ROTAS}


# ---------------- proxy / roteamento ----------------
@app.route("/api/<path:resto>", methods=["GET", "POST", "DELETE"])
def proxy(resto):
    caminho = "/api/" + resto
    rota = next((r for r in ROTAS if caminho.startswith(r[0])), None)
    if rota is None:
        return jsonify(erro="rota não encontrada no ALB"), 404
    prefixo, alvos, prefixo_destino, descricao = rota

    # Consultas automáticas do painel (polling) não são rastreadas
    rastrear = not request.headers.get("X-Sem-Trace")
    g.trace_id = (request.headers.get("X-Trace-Id") or uuid.uuid4().hex[:8]) if rastrear else None
    corpo = request.get_json(silent=True)

    rastreio.emitir(
        "http", "cliente", NO, f"{request.method} {caminho}",
        "O navegador envia a requisição HTTPS ao ALB, o único ponto de entrada "
        "público. O ALB gera um trace id para seguir a requisição.",
        corpo,
    )

    saudaveis = [a for a in alvos if saude[a]]
    if not saudaveis:
        rastreio.emitir("erro", NO, NO, "Nenhuma instância saudável",
                        f"Todas as instâncias do {descricao} falharam no health check. "
                        "O ALB responde 503 sem nem tentar.")
        resp = jsonify(erro=f"{descricao} indisponível (503)")
        resp.status_code = 503
        return _com_trace(resp)

    alvo = saudaveis[next(rodizio[prefixo]) % len(saudaveis)]
    fora = [a for a in alvos if not saude[a]]
    explicacao = f"Roteamento por caminho: '{prefixo}' vai para o {descricao}."
    if len(alvos) > 1:
        explicacao += f" Round-robin entre {', '.join(saudaveis)}: escolhido {alvo}."
    if fora:
        explicacao += f" {', '.join(fora)} está fora do rodízio (health check falhou)."

    destino = prefixo_destino + caminho[len(prefixo):]
    rastreio.emitir("http", NO, alvo, f"{request.method} {destino}", explicacao, corpo)

    try:
        r = requests.request(
            request.method, url(alvo) + destino, json=corpo, params=request.args,
            headers={"X-Trace-Id": g.trace_id or "", "X-Chamador": NO}, timeout=8,
        )
    except requests.RequestException as erro:
        rastreio.emitir("erro", NO, alvo, "Instância não respondeu", str(erro))
        return _com_trace(Response('{"erro":"502 Bad Gateway"}', 502, mimetype="application/json"))

    rastreio.emitir(
        "resposta", NO, "cliente", f"HTTP {r.status_code} → cliente",
        "O ALB repassa a resposta ao navegador. Para o cliente, a requisição terminou aqui; "
        "o que vier depois acontece em segundo plano, pelas filas.",
        _json_ou_texto(r),
    )
    return _com_trace(Response(r.content, r.status_code, mimetype="application/json"))


def _com_trace(resp):
    if g.trace_id:
        resp.headers["X-Trace-Id"] = g.trace_id
    return resp


def _json_ou_texto(r):
    try:
        return r.json()
    except ValueError:
        return r.text[:300]


# ---------------- painel: infraestrutura, tabelas e falhas ----------------
@app.get("/painel/infra")
def infra():
    try:
        filas = requests.get(url("barramento") + "/filas", timeout=1).json()
    except requests.RequestException:
        filas = {}
    return jsonify(saude=saude, filas=filas)


@app.get("/painel/tabelas")
def tabelas():
    resultado = {}
    for servico in ["acesso-A", "cadastro", "financeiro", "registro"]:
        try:
            resultado.update(requests.get(url(servico) + "/_tabelas", timeout=1).json())
        except (requests.RequestException, ValueError):
            pass
    return jsonify(resultado)


@app.post("/painel/falha/<alvo>")
def falha(alvo):
    if alvo not in ALVOS:
        return jsonify(erro="alvo inválido"), 400
    r = requests.post(url(alvo) + "/_admin/falha", json=request.get_json(), timeout=2)
    return jsonify(r.json())


# ---------------- arquivos do painel web ----------------
@app.get("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.get("/<path:arquivo>")
def estaticos(arquivo):
    return send_from_directory(WEB, arquivo)


if __name__ == "__main__":
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"[{NO}] painel em http://{HOST}:{SERVICOS[NO]}", flush=True)
    app.run(host=HOST, port=SERVICOS[NO], threaded=True, use_reloader=False)
