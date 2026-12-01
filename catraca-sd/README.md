# Catraca Universitária: microsserviços (demonstração didática da A3)

Esta é a simulação local da arquitetura descrita no documento da A3 (Sistemas Distribuídos). Cada microsserviço é um **processo Python separado, na sua própria porta**, e eles só conversam pela rede: por HTTP ou por eventos em filas. O painel web mostra, passo a passo e animado, o caminho de cada requisição:

- quem chama quem;
- quais leituras e gravações acontecem em cada banco;
- quais eventos são publicados e consumidos nas filas;
- quando a resposta volta para o cliente.

## Como rodar

Requer Python 3.10 ou superior.

```bash
cd catraca-sd
python3 -m venv .venv
source .venv/bin/activate          # no Windows: .venv\Scripts\activate
pip install -r requirements.txt
python iniciar.py
```

O painel abre sozinho em **http://127.0.0.1:8000**. Para encerrar tudo, use `Ctrl+C`.

Opções do `iniciar.py`:

- `--manter`: não apaga os dados da execução anterior;
- `--sem-navegador`: não abre o navegador.

## O que roda em cada porta

| Porta | Processo | Papel na AWS (documento da A3) |
|---|---|---|
| 8000 | `servicos/alb.py` | Application Load Balancer: entrada única, roteamento por caminho, round-robin, health check. Também serve o painel web |
| 8001 / 8011 | `servicos/acesso.py A` e `B` | Duas instâncias EC2 do serviço de **Acesso** (Zonas A e B) |
| 8002 | `servicos/cadastro.py` | Serviço de **Cadastro** (tabela `Alunos`) |
| 8003 | `servicos/financeiro.py` | Serviço **Financeiro** (tabela `Mensalidades`) |
| 8004 | `servicos/barramento.py` | **Amazon SNS** (tópicos) + **Amazon SQS** (filas, visibility timeout, DLQ) |
| 8005 | `servicos/registro.py` | **Registro de Passagens** (tabelas `Passagens` e `Ocupacao`) |
| 8006 | `servicos/notificacao.py` | Serviço de **Notificação** (e-mail e push simulados) |

Os "DynamoDB" ficam em `dados/`, com um arquivo SQLite por tabela. As operações usam os mesmos nomes da API do DynamoDB: `GetItem`, `PutItem` (inclusive a condicional), `UpdateItem` com `ADD` atômico e `Query`.

## Fluxo de uma passagem

1. O navegador (catraca) faz `POST /api/acessos` para o **ALB**.
2. O ALB escolhe uma instância saudável do **Acesso**, pelo método round-robin.
3. O Acesso faz **um único `GetItem`** na tabela `Elegibilidade`, que é uma visão materializada.
4. O Acesso decide entre LIBERADO e NEGADO e **publica** um evento no SNS.
5. A resposta volta: Acesso → ALB → navegador. **Para o cliente, a requisição termina aqui.**
6. O SNS copia o evento para cada fila assinante (fan-out). A `fila-notificacao` só recebe `AcessoNegado`, por causa do filtro da assinatura.
7. O **Registro** consome a fila e grava o histórico com escrita condicional, o que garante a idempotência. Depois, soma ±1 no contador de ocupação, que é dividido em shards.
8. A **Notificação** avisa o aluno quando o acesso é negado.

O pagamento de uma mensalidade segue o caminho inverso: o Financeiro publica `SituacaoFinanceiraAlterada` e o Acesso atualiza a `Elegibilidade`. Esse é um exemplo de **consistência eventual**.

## Roteiro de demonstração

O roteiro também aparece no painel.

1. **Caminho feliz:** Ana Souza entra no Bloco A.
2. **Pendência financeira:** Bruno Lima é barrado e recebe uma notificação.
3. **Consistência eventual:** pague a mensalidade do Bruno na Secretaria e tente de novo.
4. **Balanceamento:** derrube o `acesso-A`. O ALB passa a mandar tudo para o `acesso-B`.
5. **Fila como amortecedor:** derrube o `registro` e passe vários cartões. A `fila-registro` cresce. Religue e veja a fila esvaziar e a ocupação ser atualizada.
6. **Barramento fora do ar:** a catraca continua respondendo, mas o evento se perde. Isso abre a discussão sobre retentativas e o padrão outbox.
7. **Matrícula trancada:** reative a matrícula de Carla Mendes.

## Estrutura

```
catraca-sd/
├── iniciar.py          # sobe todos os processos e cadastra os dados de exemplo
├── config.py           # portas e endereços
├── comum/
│   ├── servico.py      # base Flask: trace id, /health, falha simulada, resposta rastreada
│   ├── banco.py        # "DynamoDB" simulado (SQLite por tabela)
│   ├── eventos.py      # publicar no SNS / consumir do SQS
│   └── rastreio.py     # rastreamento distribuído (papel do AWS X-Ray)
├── servicos/           # um arquivo por microsserviço
└── web/                # painel: index.html, estilo.css, app.js
```

## Diferenças em relação à AWS real

Esta é uma simulação para fins didáticos:

- **Comunicação:** é HTTP sem TLS, em `localhost`.
- **Bancos:** o SQLite faz o papel do DynamoDB.
- **Filas:** ficam em memória no barramento, que é um ponto único de falha. O SNS e o SQS de verdade são gerenciados e multi-AZ.
- **Rastreamento:** o trace id é criado pelo ALB e viaja no cabeçalho `X-Trace-Id` e dentro das mensagens. Na AWS, quem faz isso é o AWS X-Ray.
- **Fora da simulação:** a segurança da seção 8 do documento (IAM, KMS, VPC, WAF) e o Auto Scaling não são simulados aqui.
