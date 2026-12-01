"""
Base comum dos microsserviços: cria o app Flask com
  - propagação do trace id (cabeçalho X-Trace-Id)
  - /health (usado pelo health check do ALB)
  - /_admin/falha (liga/desliga uma falha simulada para os testes)
  - /_tabelas (mostra o conteúdo das tabelas no painel, só para fins didáticos)
  - registro automático da RESPOSTA de cada requisição no rastreamento
"""
import logging

import requests
from flask import Flask, g, jsonify, request

from comum import rastreio
from config import HOST, SERVICOS


def criar_app(no: str, tabelas=None):
    app = Flask(no)
    app.estado = {"falha": False}
    app.tabelas = tabelas or []
    rastreio.configurar(no)

    @app.before_request
    def _antes():
        g.trace_id = request.headers.get("X-Trace-Id")
        g.chamador = request.headers.get("X-Chamador", "cliente")
        if app.estado["falha"] and not request.path.startswith("/_admin"):
            return jsonify(erro=f"{no} fora do ar (falha simulada)"), 503

    @app.after_request
    def _depois(resposta):
        # Toda resposta de uma requisição rastreada vira um passo "resposta"
        if (getattr(g, "trace_id", None)
                and not getattr(g, "sem_passo_de_resposta", False)
                and not request.path.startswith(("/_", "/health"))):
            corpo = resposta.get_json(silent=True)
            rastreio.emitir(
                "resposta", de=no, para=g.chamador,
                titulo=f"HTTP {resposta.status_code} → {g.chamador}",
                explicacao=f"{no} devolve a resposta para quem chamou ({g.chamador}).",
                dados=corpo,
            )
        return resposta

    @app.get("/health")
    def _health():
        return jsonify(ok=True, servico=no)

    @app.post("/_admin/falha")
    def _falha():
        app.estado["falha"] = bool((request.get_json(silent=True) or {}).get("ativa"))
        return jsonify(servico=no, falha=app.estado["falha"])

    @app.get("/_tabelas")
    def _tabelas():
        return jsonify({t.nome: t.scan() for t in app.tabelas})

    return app


def chamar(metodo, destino: str, caminho: str, json=None, explicacao=""):
    """Chamada HTTP síncrona para outro serviço, levando o trace id junto."""
    rastreio.emitir(
        "http", de=rastreio.NO_ATUAL, para=destino,
        titulo=f"{metodo} {caminho}", explicacao=explicacao, dados=json,
    )
    return requests.request(
        metodo,
        f"http://{HOST}:{SERVICOS[destino]}{caminho}",
        json=json,
        headers={"X-Trace-Id": rastreio.trace_atual() or "", "X-Chamador": rastreio.NO_ATUAL},
        timeout=5,
    )


def rodar(app, no: str):
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"[{no}] ouvindo em http://{HOST}:{SERVICOS[no]}", flush=True)
    app.run(host=HOST, port=SERVICOS[no], threaded=True, use_reloader=False)
