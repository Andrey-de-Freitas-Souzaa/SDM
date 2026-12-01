"""
"DynamoDB" simulado.

Cada Tabela é um arquivo SQLite separado em dados/, guardando itens JSON por
chave (chave de partição + chave de ordenação opcional), como no DynamoDB.
Várias instâncias de um serviço (acesso-A e acesso-B) podem usar a mesma
tabela ao mesmo tempo, assim como na AWS.

As operações têm os mesmos nomes da API do DynamoDB (GetItem, PutItem,
UpdateItem, Query, Scan) e cada uma emite um evento de rastreamento para o
painel mostrar a leitura/gravação.
"""
import json
import sqlite3
import time

from config import DADOS_DIR
from comum import rastreio


class Tabela:
    def __init__(self, nome, chave_particao, no_diagrama, chave_ordenacao=None):
        self.nome = nome
        self.pk = chave_particao
        self.sk = chave_ordenacao
        self.no = no_diagrama  # nó do banco no diagrama (ex.: "db-elegibilidade")
        DADOS_DIR.mkdir(exist_ok=True)
        self.arquivo = DADOS_DIR / f"{nome}.db"
        with self._con() as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS itens (chave TEXT PRIMARY KEY, item TEXT NOT NULL)"
            )

    # ---------- utilidades internas ----------
    def _con(self):
        con = sqlite3.connect(self.arquivo, timeout=10, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        return con

    def _chave(self, item):
        k = str(item[self.pk])
        if self.sk:
            k += "#" + str(item[self.sk])
        return k

    def _chave_txt(self, chave):
        return ", ".join(f"{k}={v}" for k, v in chave.items())

    def _emitir(self, tipo, operacao, chave, explicacao, dados=None, inicio=None):
        ms = f" ({(time.perf_counter() - inicio) * 1000:.1f} ms)" if inicio else ""
        dados = {"tabela": self.nome, **(dados or {})}
        rastreio.emitir(
            tipo,
            de=rastreio.NO_ATUAL,
            para=self.no,
            titulo=f"{operacao} {self.nome} [{chave}]{ms}",
            explicacao=explicacao,
            dados=dados,
        )

    # ---------- API estilo DynamoDB ----------
    def get_item(self, chave: dict, explicacao=""):
        inicio = time.perf_counter()
        with self._con() as con:
            linha = con.execute(
                "SELECT item FROM itens WHERE chave=?", (self._chave(chave),)
            ).fetchone()
        item = json.loads(linha[0]) if linha else None
        self._emitir(
            "db-leitura", "GetItem", self._chave_txt(chave),
            explicacao or "Leitura por chave: o DynamoDB vai direto na partição certa.",
            {"chave": chave, "item_encontrado": item}, inicio,
        )
        return item

    def put_item(self, item: dict, so_se_nao_existir=False, explicacao=""):
        """Grava o item. Com so_se_nao_existir=True vira uma escrita condicional
        (attribute_not_exists) — é assim que garantimos idempotência."""
        inicio = time.perf_counter()
        chave = self._chave(item)
        with self._con() as con:
            if so_se_nao_existir:
                cur = con.execute(
                    "INSERT OR IGNORE INTO itens (chave, item) VALUES (?, ?)",
                    (chave, json.dumps(item, ensure_ascii=False)),
                )
                gravou = cur.rowcount == 1
            else:
                con.execute(
                    "INSERT OR REPLACE INTO itens (chave, item) VALUES (?, ?)",
                    (chave, json.dumps(item, ensure_ascii=False)),
                )
                gravou = True
        if gravou:
            self._emitir("db-escrita", "PutItem", chave,
                         explicacao or "Item gravado na tabela.", {"item": item}, inicio)
        else:
            self._emitir(
                "db-leitura", "PutItem condicional RECUSADO", chave,
                "O item já existia (ConditionalCheckFailed). Mensagem duplicada: "
                "nada é gravado de novo — isso é idempotência.",
                {"item": item}, inicio,
            )
        return gravou

    def update_item(self, chave: dict, definir: dict = None, somar: dict = None, explicacao=""):
        """UpdateItem atômico: SET de atributos e/ou ADD em contadores."""
        inicio = time.perf_counter()
        k = self._chave(chave)
        with self._con() as con:
            con.execute("BEGIN IMMEDIATE")  # trava a linha: atualização atômica
            linha = con.execute("SELECT item FROM itens WHERE chave=?", (k,)).fetchone()
            item = json.loads(linha[0]) if linha else dict(chave)
            for atributo, valor in (definir or {}).items():
                item[atributo] = valor
            for atributo, valor in (somar or {}).items():
                item[atributo] = item.get(atributo, 0) + valor
            con.execute(
                "INSERT OR REPLACE INTO itens (chave, item) VALUES (?, ?)",
                (k, json.dumps(item, ensure_ascii=False)),
            )
            con.execute("COMMIT")
        partes = []
        if definir:
            partes.append("SET " + ", ".join(definir))
        if somar:
            partes.append("ADD " + ", ".join(f"{a} {v:+d}" for a, v in somar.items()))
        self._emitir(
            "db-escrita", "UpdateItem", k,
            explicacao or "Atualização atômica: " + " | ".join(partes),
            {"alteracao": {"SET": definir, "ADD": somar}, "item_resultante": item}, inicio,
        )
        return item

    def query(self, atributo, valor, explicacao=""):
        """Simula uma consulta por índice secundário (GSI) num atributo."""
        inicio = time.perf_counter()
        itens = [i for i in self.scan() if i.get(atributo) == valor]
        self._emitir(
            "db-leitura", f"Query (índice {atributo})", f"{atributo}={valor}",
            explicacao or "Consulta por índice: busca todos os itens com esse valor.",
            {"encontrados": len(itens), "itens": itens}, inicio,
        )
        return itens

    def scan(self):
        """Lê a tabela inteira (sem rastrear; usado pelo painel)."""
        with self._con() as con:
            linhas = con.execute("SELECT item FROM itens ORDER BY chave").fetchall()
        return [json.loads(l[0]) for l in linhas]
