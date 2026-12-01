"""
Microsserviço de CADASTRO — alunos, carteirinhas e situação da matrícula.

Dono exclusivo da tabela Alunos. Quando algo muda, publica o evento
MatriculaAlterada no tópico 'cadastro' para quem tiver interesse (Acesso).
"""
from flask import jsonify, request

from comum.banco import Tabela
from comum.eventos import publicar
from comum.servico import criar_app, rodar

NO = "cadastro"
app = criar_app(NO)
alunos = Tabela("Alunos", "alunoId", "db-alunos")
app.tabelas = [alunos]


def _publicar_matricula(aluno):
    publicar(
        "cadastro", "MatriculaAlterada",
        {"alunoId": aluno["alunoId"], "nome": aluno["nome"],
         "cartoes": aluno["cartoes"], "ativa": aluno["situacaoMatricula"] == "ativa"},
        explicacao="Avisa os outros serviços que a matrícula mudou. O Cadastro não "
                   "chama o Acesso diretamente: só publica o fato.",
    )


@app.get("/alunos")
def listar():
    return jsonify(alunos.scan())


@app.post("/alunos")
def criar():
    aluno = request.get_json()
    alunos.put_item(aluno, explicacao="Novo aluno gravado na tabela Alunos.")
    _publicar_matricula(aluno)
    return jsonify(aluno), 201


@app.post("/alunos/<aluno_id>/matricula")
def alterar_matricula(aluno_id):
    ativa = bool(request.get_json().get("ativa"))
    aluno = alunos.update_item(
        {"alunoId": aluno_id},
        definir={"situacaoMatricula": "ativa" if ativa else "trancada"},
        explicacao="A secretaria alterou a situação da matrícula.",
    )
    _publicar_matricula(aluno)
    return jsonify(aluno)


if __name__ == "__main__":
    rodar(app, NO)
