"""
Cliente do barramento de eventos (simula Amazon SNS + Amazon SQS).

- publicar(): manda um evento para um TÓPICO (SNS). O barramento copia a
  mensagem para cada FILA (SQS) assinante — padrão fan-out.
- iniciar_consumidor(): cria uma thread que fica buscando mensagens numa fila,
  processa e confirma (apaga) a mensagem. Se o processamento falhar, a mensagem
  NÃO é apagada: ela volta a ficar visível depois do "visibility timeout" e é
  reentregue. Depois de 3 tentativas vai para a fila de mensagens mortas (DLQ).
"""
import threading
import time
import uuid

import requests

from comum import rastreio
from config import url


def publicar(topico: str, tipo: str, corpo: dict, explicacao=""):
    evento_id = uuid.uuid4().hex[:12]
    mensagem = {"eventoId": evento_id, "tipo": tipo, "corpo": corpo}
    rastreio.emitir(
        "publicar", de=rastreio.NO_ATUAL, para="barramento",
        titulo=f"Publica {tipo} no tópico '{topico}' (SNS)",
        explicacao=explicacao or "Publicação assíncrona: quem publica não sabe quem vai consumir.",
        dados=mensagem,
    )
    try:
        r = requests.post(
            f"{url('barramento')}/topicos/{topico}/publicar",
            json={**mensagem, "trace_id": rastreio.trace_atual()},
            headers={"X-Trace-Id": rastreio.trace_atual() or "", "X-Chamador": rastreio.NO_ATUAL},
            timeout=3,
        )
        falhou = r.status_code != 200
    except requests.RequestException:
        falhou = True
    if falhou:
        rastreio.emitir(
            "erro", rastreio.NO_ATUAL, "barramento", f"Evento {tipo} PERDIDO: barramento fora do ar",
            "Na AWS o SNS é gerenciado e replicado em várias zonas, então isso é raro. "
            "Num sistema real usaríamos retentativas ou o padrão 'outbox' para não perder o evento.",
        )
    return evento_id


def iniciar_consumidor(app, fila: str, processar):
    """processar(mensagem) -> texto opcional descrevendo o que foi feito."""

    def laco():
        sessao = requests.Session()
        while True:
            if app.estado["falha"]:
                time.sleep(0.5)  # serviço "fora do ar": não consome, a fila acumula
                continue
            try:
                r = sessao.get(f"{url('barramento')}/filas/{fila}/receber", timeout=3)
            except requests.RequestException:
                time.sleep(1)
                continue
            if r.status_code != 200:
                time.sleep(0.4)
                continue
            msg = r.json()
            rastreio.definir_trace_da_thread(msg.get("trace_id"))
            rastreio.emitir(
                "consumir", de="barramento", para=rastreio.NO_ATUAL,
                titulo=f"{rastreio.NO_ATUAL} recebe {msg['tipo']} da '{fila}' "
                       f"(tentativa {msg['tentativas']})",
                explicacao="O consumidor busca a mensagem na fila SQS (polling) "
                           "no seu próprio ritmo.",
                dados=msg,
            )
            try:
                processar(msg)
                sessao.delete(
                    f"{url('barramento')}/filas/{fila}/mensagens/{msg['recibo']}", timeout=3
                )
                rastreio.emitir(
                    "fila", de=rastreio.NO_ATUAL, para="barramento",
                    titulo=f"DeleteMessage na '{fila}' (confirmação)",
                    explicacao="Processou com sucesso, então apaga a mensagem da fila. "
                               "Se não apagasse, ela seria entregue de novo.",
                )
            except Exception as erro:  # noqa: BLE001
                rastreio.emitir(
                    "erro", de=rastreio.NO_ATUAL, para=rastreio.NO_ATUAL,
                    titulo=f"Falha ao processar: {erro}",
                    explicacao="A mensagem não é apagada. Ela volta para a fila após o "
                               "visibility timeout e será tentada de novo.",
                )
            finally:
                rastreio.definir_trace_da_thread(None)

    threading.Thread(target=laco, daemon=True).start()
