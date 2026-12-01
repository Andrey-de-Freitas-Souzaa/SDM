"""
Microsserviço de NOTIFICAÇÃO — avisa o aluno quando o acesso é negado.

Consome a fila-notificacao, que só recebe AcessoNegado (filtro no SNS).
Aqui o envio de e-mail/push é simulado e guardado em memória.
"""
from collections import deque
from datetime import datetime

from flask import jsonify

from comum import rastreio
from comum.eventos import iniciar_consumidor
from comum.servico import criar_app, rodar

NO = "notificacao"
app = criar_app(NO)
enviadas = deque(maxlen=30)


def ao_receber(msg):
    p = msg["corpo"]
    texto = (f"Olá, {p['nome']}. Seu acesso em {p['predio']} foi negado: "
             f"{p['motivo']} Procure a secretaria.")
    enviadas.appendleft({"para": p["nome"], "texto": texto,
                         "quando": datetime.now().strftime("%H:%M:%S")})
    rastreio.emitir(
        "decisao", NO, NO, f"E-mail e push enviados para {p['nome']}",
        "Notificação simulada (na AWS poderia usar Amazon SES ou SNS mobile push).",
        {"mensagem": texto},
    )


@app.get("/notificacoes")
def listar():
    return jsonify(list(enviadas))


iniciar_consumidor(app, "fila-notificacao", ao_receber)

if __name__ == "__main__":
    rodar(app, NO)
