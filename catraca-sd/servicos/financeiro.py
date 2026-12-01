"""
Microsserviço FINANCEIRO — mensalidades e baixas de pagamento (vindas do ERP).

Dono exclusivo da tabela Mensalidades. Sempre que a situação de um aluno pode
ter mudado, recalcula se ele está em dia e publica SituacaoFinanceiraAlterada.
"""
from datetime import date, timedelta

from flask import jsonify, request

from comum.banco import Tabela
from comum.eventos import publicar
from comum.servico import criar_app, rodar

NO = "financeiro"
app = criar_app(NO)
mensalidades = Tabela("Mensalidades", "alunoId", "db-mensalidades", chave_ordenacao="competencia")
app.tabelas = [mensalidades]


def _em_dia(aluno_id) -> bool:
    hoje = date.today().isoformat()
    itens = mensalidades.query(
        "alunoId", aluno_id,
        explicacao="Busca todas as mensalidades do aluno para recalcular a situação.",
    )
    return not any(m["status"] == "aberta" and m["vencimento"] < hoje for m in itens)


def _publicar_situacao(aluno_id):
    em_dia = _em_dia(aluno_id)
    publicar(
        "financeiro", "SituacaoFinanceiraAlterada", {"alunoId": aluno_id, "emDia": em_dia},
        explicacao=f"Publica que o aluno está {'EM DIA' if em_dia else 'INADIMPLENTE'}. "
                   "Só o resultado sai daqui; valores ficam no Financeiro (LGPD).",
    )
    return em_dia


@app.get("/mensalidades/<aluno_id>")
def listar(aluno_id):
    return jsonify([m for m in mensalidades.scan() if m["alunoId"] == aluno_id])


@app.post("/mensalidades")
def criar():
    m = request.get_json()
    mensalidades.put_item(m, explicacao="Mensalidade gravada.")
    _publicar_situacao(m["alunoId"])
    return jsonify(m), 201


@app.post("/mensalidades/<aluno_id>/<competencia>/pagar")
def pagar(aluno_id, competencia):
    item = mensalidades.update_item(
        {"alunoId": aluno_id, "competencia": competencia},
        definir={"status": "paga", "pagaEm": date.today().isoformat()},
        explicacao="Baixa de pagamento (na vida real chegaria pelo webhook do ERP).",
    )
    em_dia = _publicar_situacao(aluno_id)
    return jsonify(mensalidade=item, emDia=em_dia)


@app.post("/mensalidades/<aluno_id>/gerar-atraso")
def gerar_atraso(aluno_id):
    vencida = date.today() - timedelta(days=15)
    m = {"alunoId": aluno_id, "competencia": f"{vencida:%Y-%m}-extra",
         "valor": 1290.00, "vencimento": vencida.isoformat(), "status": "aberta"}
    mensalidades.put_item(m, explicacao="Lança uma mensalidade já vencida (para o teste).")
    em_dia = _publicar_situacao(aluno_id)
    return jsonify(mensalidade=m, emDia=em_dia), 201


if __name__ == "__main__":
    rodar(app, NO)
