"""
Barramento de eventos: simula Amazon SNS (tópicos) + Amazon SQS (filas).

Tópicos e assinaturas (fan-out):
  passagens  -> fila-registro (todos os eventos)
             -> fila-notificacao (só AcessoNegado: "filter policy" do SNS)
  cadastro   -> fila-acesso
  financeiro -> fila-acesso

Cada fila tem visibility timeout e fila de mensagens mortas (DLQ).
"""
import threading
import time
import uuid

from flask import g, jsonify, request

from comum import rastreio
from comum.servico import criar_app, rodar

NO = "barramento"
VISIBILITY_TIMEOUT = 5.0   # segundos que a mensagem fica invisível após ser entregue
MAX_TENTATIVAS = 3         # depois disso vai para a DLQ

ASSINATURAS = {
    "passagens": [("fila-registro", None), ("fila-notificacao", {"AcessoNegado"})],
    "cadastro": [("fila-acesso", None)],
    "financeiro": [("fila-acesso", None)],
}
FILAS = sorted({f for subs in ASSINATURAS.values() for f, _ in subs})

filas = {f: [] for f in FILAS}
dlq = {f: [] for f in FILAS}
trava = threading.Lock()

app = criar_app(NO)


@app.post("/topicos/<topico>/publicar")
def publicar(topico):
    g.sem_passo_de_resposta = True
    msg = request.get_json()
    for fila, filtro in ASSINATURAS.get(topico, []):
        if filtro and msg["tipo"] not in filtro:
            rastreio.emitir(
                "fila", NO, NO, f"SNS NÃO entrega {msg['tipo']} à '{fila}' (filtro)",
                f"A assinatura da '{fila}' tem filtro: só aceita {', '.join(filtro)}.",
            )
            continue
        with trava:
            filas[fila].append({
                **msg, "fila": fila, "tentativas": 0, "visivel_em": 0.0,
                "recibo": None, "enfileirada_em": time.time(),
            })
            tamanho = len(filas[fila])
        rastreio.emitir(
            "fila", NO, NO, f"SNS copia {msg['tipo']} para a '{fila}' (SQS)",
            f"Fan-out: cada fila assinante recebe sua própria cópia. "
            f"A '{fila}' agora tem {tamanho} mensagem(ns).",
            {"fila": fila, "eventoId": msg["eventoId"]},
        )
    return jsonify(ok=True, eventoId=msg["eventoId"])


@app.get("/filas/<fila>/receber")
def receber(fila):
    agora = time.time()
    with trava:
        for msg in list(filas[fila]):
            if msg["visivel_em"] > agora:
                continue  # está "em voo" com outro consumidor
            if msg["tentativas"] >= MAX_TENTATIVAS:
                filas[fila].remove(msg)
                dlq[fila].append(msg)
                rastreio.emitir(
                    "erro", NO, NO, f"Mensagem movida para a DLQ da '{fila}'",
                    f"Falhou {MAX_TENTATIVAS} vezes. Vai para a fila de mensagens "
                    "mortas para alguém investigar, sem travar a fila.",
                    msg, trace_id=msg.get("trace_id"),
                )
                continue
            msg["tentativas"] += 1
            msg["visivel_em"] = agora + VISIBILITY_TIMEOUT
            msg["recibo"] = uuid.uuid4().hex[:10]
            return jsonify(msg)
    return ("", 204)


@app.delete("/filas/<fila>/mensagens/<recibo>")
def apagar(fila, recibo):
    with trava:
        filas[fila] = [m for m in filas[fila] if m["recibo"] != recibo]
    return jsonify(ok=True)


@app.get("/filas")
def status():
    agora = time.time()
    with trava:
        return jsonify({
            f: {
                "visiveis": sum(1 for m in filas[f] if m["visivel_em"] <= agora),
                "em_voo": sum(1 for m in filas[f] if m["visivel_em"] > agora),
                "dlq": len(dlq[f]),
            }
            for f in FILAS
        })


if __name__ == "__main__":
    rodar(app, NO)
