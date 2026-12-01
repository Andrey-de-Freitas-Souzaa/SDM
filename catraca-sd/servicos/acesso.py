"""
Microsserviço de ACESSO — decide se a catraca libera ou bloqueia.

Ponto-chave da arquitetura: ele NÃO chama Cadastro nem Financeiro a cada
passagem. Ele mantém a tabela Elegibilidade (uma "visão materializada"),
atualizada pelos eventos MatriculaAlterada e SituacaoFinanceiraAlterada que
chegam pela fila-acesso. Na passagem basta UMA leitura por chave.

Rode duas instâncias (A e B) para ver o ALB balanceando a carga:
    python -m servicos.acesso A
    python -m servicos.acesso B
"""
import sys
from datetime import datetime

from flask import jsonify, request

from comum import rastreio
from comum.banco import Tabela
from comum.eventos import iniciar_consumidor, publicar
from comum.servico import criar_app, rodar

INSTANCIA = sys.argv[1] if len(sys.argv) > 1 else "A"
NO = f"acesso-{INSTANCIA}"

app = criar_app(NO)
elegibilidade = Tabela("Elegibilidade", "cartaoId", "db-elegibilidade")
app.tabelas = [elegibilidade]


@app.post("/acessos")
def registrar_acesso():
    req = request.get_json()
    sentido = req.get("sentido", "entrada")

    item = elegibilidade.get_item(
        {"cartaoId": req["cartaoId"]},
        explicacao="Uma única leitura por chave (cartaoId) na visão materializada. "
                   "Não precisa chamar Cadastro nem Financeiro: por isso é rápido.",
    )

    if sentido == "saida":
        liberado, motivo = True, "Saída é sempre liberada (só conta para a ocupação)."
    elif item is None:
        liberado, motivo = False, "Cartão desconhecido."
    elif not item.get("matriculaAtiva", False):
        liberado, motivo = False, "Matrícula inativa ou trancada."
    elif not item.get("mensalidadeEmDia", False):
        liberado, motivo = False, "Pendência financeira."
    else:
        liberado, motivo = True, "Matrícula ativa e mensalidade em dia."

    resultado = "LIBERADO" if liberado else "NEGADO"
    rastreio.emitir(
        "decisao", NO, NO, f"Decisão: {resultado}", motivo,
        {"matriculaAtiva": (item or {}).get("matriculaAtiva"),
         "mensalidadeEmDia": (item or {}).get("mensalidadeEmDia")},
    )

    evento = {
        "cartaoId": req["cartaoId"],
        "alunoId": (item or {}).get("alunoId", "desconhecido"),
        "nome": (item or {}).get("nome", "Desconhecido"),
        "catracaId": req.get("catracaId"),
        "predio": req.get("predio"),
        "sentido": sentido,
        "dataHora": datetime.now().isoformat(timespec="milliseconds"),
        "resultado": resultado,
        "motivo": motivo,
    }
    publicar(
        "passagens", "PassagemRegistrada" if liberado else "AcessoNegado", evento,
        explicacao="O registro da passagem é feito DEPOIS, por outro serviço. "
                   "A catraca não precisa esperar a gravação do histórico.",
    )

    return jsonify(
        resultado=resultado,
        mensagem="Bem-vindo(a)!" if liberado and sentido == "entrada"
        else ("Até logo!" if liberado else "Acesso negado. Procure a secretaria."),
        atendido_por=NO,
    )


def ao_receber(msg):
    """Atualiza a visão materializada com eventos de Cadastro e Financeiro."""
    corpo = msg["corpo"]
    agora = datetime.now().isoformat(timespec="seconds")

    if msg["tipo"] == "MatriculaAlterada":
        for cartao in corpo["cartoes"]:
            elegibilidade.update_item(
                {"cartaoId": cartao},
                definir={"alunoId": corpo["alunoId"], "nome": corpo["nome"],
                         "matriculaAtiva": corpo["ativa"], "atualizadoEm": agora},
                explicacao="Atualiza a visão materializada com a situação da matrícula.",
            )

    elif msg["tipo"] == "SituacaoFinanceiraAlterada":
        itens = elegibilidade.query(
            "alunoId", corpo["alunoId"],
            explicacao="Busca os cartões deste aluno pelo índice alunoId.",
        )
        if not itens:
            # O evento financeiro chegou antes do cadastro: ordem não garantida!
            raise RuntimeError("cartão do aluno ainda não existe; tentar de novo depois")
        for item in itens:
            elegibilidade.update_item(
                {"cartaoId": item["cartaoId"]},
                definir={"mensalidadeEmDia": corpo["emDia"], "atualizadoEm": agora},
                explicacao="Atualiza a visão materializada com a situação financeira. "
                           "A partir daqui a catraca já usa o valor novo "
                           "(consistência eventual).",
            )


iniciar_consumidor(app, "fila-acesso", ao_receber)

if __name__ == "__main__":
    rodar(app, NO)
