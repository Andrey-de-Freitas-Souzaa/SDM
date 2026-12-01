"""
Microsserviço de REGISTRO DE PASSAGENS — histórico e ocupação em tempo real.

Consome a fila-registro. Para cada passagem:
  1. grava em Passagens com escrita CONDICIONAL (idempotência: se a mesma
     mensagem chegar duas vezes, a segunda não é gravada);
  2. soma +1 (entrada) ou -1 (saída) no contador de Ocupacao do prédio.
     O contador é dividido em "shards" para não criar uma partição quente.
"""
import random
from collections import defaultdict

from flask import jsonify, request

from comum.banco import Tabela
from comum.eventos import iniciar_consumidor
from comum.servico import criar_app, rodar

NO = "registro"
SHARDS = 4

app = criar_app(NO)
passagens = Tabela("Passagens", "alunoId", "db-passagens", chave_ordenacao="dataHoraCatraca")
ocupacao = Tabela("Ocupacao", "predioShard", "db-passagens")
app.tabelas = [passagens, ocupacao]


def ao_receber(msg):
    p = msg["corpo"]
    item = {**p, "dataHoraCatraca": f"{p['dataHora']}#{p['catracaId']}", "eventoId": msg["eventoId"]}
    nova = passagens.put_item(
        item, so_se_nao_existir=True,
        explicacao="Grava o histórico com escrita condicional (attribute_not_exists): "
                   "garante que a mesma passagem nunca é contada duas vezes.",
    )
    if nova and p["resultado"] == "LIBERADO":
        shard = random.randrange(SHARDS)
        ocupacao.update_item(
            {"predioShard": f"{p['predio']}#{shard}"},
            definir={"predio": p["predio"]},
            somar={"presentes": 1 if p["sentido"] == "entrada" else -1},
            explicacao=f"Contador atômico (ADD) no shard {shard} do prédio. "
                       f"A ocupação total é a soma dos {SHARDS} shards.",
        )


@app.get("/ocupacao")
def ver_ocupacao():
    total = defaultdict(int)
    for item in ocupacao.scan():
        total[item["predio"]] += item.get("presentes", 0)
    return jsonify({predio: max(0, n) for predio, n in sorted(total.items())})


@app.get("/passagens")
def ver_passagens():
    limite = int(request.args.get("limite", 15))
    todas = sorted(passagens.scan(), key=lambda p: p["dataHora"], reverse=True)
    return jsonify(todas[:limite])


iniciar_consumidor(app, "fila-registro", ao_receber)

if __name__ == "__main__":
    rodar(app, NO)
