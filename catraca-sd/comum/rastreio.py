"""
Rastreamento distribuído (didático).

Toda requisição recebe um "trace id" no ALB. Esse id viaja no cabeçalho HTTP
`X-Trace-Id` de serviço em serviço e também dentro das mensagens das filas.
Cada serviço "emite" eventos dizendo o que fez (chamou alguém, leu o banco,
gravou no banco, publicou um evento...). O painel web junta os eventos de um
mesmo trace id e mostra o caminho completo da requisição.

Na AWS, o papel equivalente é do AWS X-Ray.
"""
import itertools
import queue
import threading
import time

import requests

try:
    from flask import g, has_request_context
except ImportError:  # pragma: no cover
    g = None

    def has_request_context():
        return False

from config import URL_RASTREIO

# Nome do nó (ex.: "acesso-A") deste processo; definido em criar_app()
NO_ATUAL = "?"

_fila_envio: "queue.Queue[dict]" = queue.Queue()
_local = threading.local()
_seq = itertools.count()
_destino_local = None  # o ALB grava direto na memória, sem HTTP
_enviador_iniciado = False


def configurar(no: str, destino_local=None):
    """Chamado uma vez por processo."""
    global NO_ATUAL, _destino_local, _enviador_iniciado
    NO_ATUAL = no
    _destino_local = destino_local
    if destino_local is None and not _enviador_iniciado:
        threading.Thread(target=_enviador, daemon=True).start()
        _enviador_iniciado = True


def trace_atual():
    """Trace id da requisição (ou da mensagem de fila) sendo processada agora."""
    if has_request_context():
        return getattr(g, "trace_id", None)
    return getattr(_local, "trace_id", None)


def definir_trace_da_thread(trace_id):
    """Usado pelas threads consumidoras de fila (fora de uma requisição HTTP)."""
    _local.trace_id = trace_id


def emitir(tipo, de, para, titulo, explicacao="", dados=None, trace_id=None):
    """
    Registra um passo do caminho.

    tipo: http | resposta | db-leitura | db-escrita | publicar | fila |
          consumir | decisao | erro
    de/para: nós do diagrama (ex.: "alb" -> "acesso-A")
    """
    tid = trace_id or trace_atual()
    if not tid:
        return  # requisições de consulta do painel não são rastreadas
    evento = {
        "trace_id": tid,
        "ts": time.time() * 1000,  # milissegundos
        "seq": next(_seq),
        "emissor": NO_ATUAL,
        "tipo": tipo,
        "de": de,
        "para": para,
        "titulo": titulo,
        "explicacao": explicacao,
        "dados": dados,
    }
    if _destino_local:
        _destino_local([evento])
    else:
        _fila_envio.put(evento)


def _enviador():
    """Thread que envia os eventos em lote para o coletor (fora do caminho crítico)."""
    sessao = requests.Session()
    while True:
        lote = [_fila_envio.get()]
        while not _fila_envio.empty() and len(lote) < 100:
            lote.append(_fila_envio.get_nowait())
        try:
            sessao.post(URL_RASTREIO, json=lote, timeout=2)
        except requests.RequestException:
            pass  # rastreamento nunca pode derrubar o serviço
