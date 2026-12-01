"""
Sobe todos os microsserviços (cada um em um processo e porta próprios),
cadastra os dados de exemplo e abre o painel no navegador.

    python iniciar.py             # começa do zero
    python iniciar.py --manter    # mantém os dados da execução anterior

Ctrl+C encerra tudo.
"""
import shutil
import subprocess
import sys
import time
import webbrowser
from datetime import date, timedelta
from pathlib import Path

import requests

from config import DADOS_DIR, SERVICOS, url

RAIZ = Path(__file__).resolve().parent

PROCESSOS = [
    ("barramento", ["servicos.barramento"]),
    ("cadastro", ["servicos.cadastro"]),
    ("financeiro", ["servicos.financeiro"]),
    ("acesso-A", ["servicos.acesso", "A"]),
    ("acesso-B", ["servicos.acesso", "B"]),
    ("registro", ["servicos.registro"]),
    ("notificacao", ["servicos.notificacao"]),
    ("alb", ["servicos.alb"]),
]


def esperar_saude(nome, limite=20):
    caminho = "/" if nome == "alb" else "/health"
    fim = time.time() + limite
    while time.time() < fim:
        try:
            if requests.get(url(nome) + caminho, timeout=0.5).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"{nome} não subiu na porta {SERVICOS[nome]}")


def mes(delta_meses):
    d = date.today().replace(day=1)
    ano, m = d.year, d.month + delta_meses
    while m < 1:
        m += 12
        ano -= 1
    while m > 12:
        m -= 12
        ano += 1
    return f"{ano}-{m:02d}"


def popular():
    hoje = date.today()
    futuro = (hoje + timedelta(days=7)).isoformat()
    passado = (hoje - timedelta(days=20)).isoformat()
    alunos = [
        ("A001", "Ana Souza", "Ciência da Computação", "C-1001", "ativa", "paga"),
        ("A002", "Bruno Lima", "Engenharia Civil", "C-1002", "ativa", "atrasada"),
        ("A003", "Carla Mendes", "Direito", "C-1003", "trancada", "paga"),
        ("A004", "Diego Rocha", "Análise e Desenv. de Sistemas", "C-1004", "ativa", "paga"),
    ]
    for aluno_id, nome, curso, cartao, situacao, financeiro in alunos:
        requests.post(url("cadastro") + "/alunos", json={
            "alunoId": aluno_id, "nome": nome, "curso": curso,
            "cartoes": [cartao], "situacaoMatricula": situacao,
        }, timeout=5)
    time.sleep(1.5)  # deixa o Acesso criar os cartões antes dos eventos financeiros
    for aluno_id, *_, financeiro in alunos:
        requests.post(url("financeiro") + "/mensalidades", json={
            "alunoId": aluno_id, "competencia": mes(-1), "valor": 1290.00,
            "vencimento": passado,
            "status": "aberta" if financeiro == "atrasada" else "paga",
        }, timeout=5)
        requests.post(url("financeiro") + "/mensalidades", json={
            "alunoId": aluno_id, "competencia": mes(0), "valor": 1290.00,
            "vencimento": futuro, "status": "aberta",
        }, timeout=5)


def main():
    if "--manter" not in sys.argv and DADOS_DIR.exists():
        shutil.rmtree(DADOS_DIR)

    procs = []
    try:
        for nome, args in PROCESSOS:
            procs.append(subprocess.Popen([sys.executable, "-m", *args], cwd=RAIZ))
            esperar_saude(nome)
        if "--manter" not in sys.argv:
            print("Cadastrando dados de exemplo...", flush=True)
            popular()
        painel = url("alb")
        print(f"\n  Tudo no ar! Painel: {painel}\n  Ctrl+C para encerrar.\n", flush=True)
        if "--sem-navegador" not in sys.argv:
            webbrowser.open(painel)
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
        print("Um dos serviços parou. Encerrando os demais.")
    except KeyboardInterrupt:
        print("\nEncerrando...")
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
