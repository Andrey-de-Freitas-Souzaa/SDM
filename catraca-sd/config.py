"""
Configuração central: portas e endereços de cada microsserviço.

Cada serviço roda em um PROCESSO separado, na sua própria porta, e só conversa
com os outros pela rede (HTTP). Isso simula, na sua máquina, o que na AWS seriam
grupos de instâncias EC2 diferentes atrás de um Application Load Balancer.
"""
from pathlib import Path

HOST = "127.0.0.1"

# nome do nó (como aparece no diagrama)  ->  porta
SERVICOS = {
    "alb": 8000,          # Application Load Balancer + painel web
    "acesso-A": 8001,     # serviço de Acesso, instância na "Zona A"
    "acesso-B": 8011,     # serviço de Acesso, instância na "Zona B"
    "cadastro": 8002,
    "financeiro": 8003,
    "barramento": 8004,   # simula Amazon SNS (tópicos) + Amazon SQS (filas)
    "registro": 8005,     # Registro de Passagens
    "notificacao": 8006,
}


def url(nome: str) -> str:
    return f"http://{HOST}:{SERVICOS[nome]}"


# Para onde todos os serviços mandam os eventos de rastreamento (o ALB guarda e
# o painel web lê). Em produção isso seria o AWS X-Ray / CloudWatch.
URL_RASTREIO = url("alb") + "/_trace"

# Onde ficam os arquivos dos "bancos DynamoDB" simulados (um arquivo por tabela)
DADOS_DIR = Path(__file__).parent / "dados"
