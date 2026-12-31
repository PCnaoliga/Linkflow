# LinkFlow

Serviço pessoal de captura e triagem de links. Esta primeira etapa prepara o PostgreSQL local, a migração inicial e a API mínima. Ainda não há captura de links, bot ou integração com o Obsidian.

## Grade de desenvolvimento

| Etapa | Entrega | Depende de | Critério de aceite |
| --- | --- | --- | --- |
| **0.1 · Configuração** | `.gitignore`, `.env.example` e `pyproject.toml` | — | Dependências instaláveis; `.env` e artefatos locais ignorados; variáveis do Telegram apenas reservadas. |
| **0.2 · Banco local** | `docker-compose.yml` só com PostgreSQL | 0.1 | Banco acessível apenas via loopback no host e dados persistidos em volume. |
| **0.3 · Esquema inicial** | Alembic e tabela `links` | 0.2 | Migração aplica em banco vazio; tabela tem UUID, URL única, domínio, status inicial `inbox` e data de captura. |
| **0.4 · Saúde da API** | FastAPI com `GET /health` | 0.2 | Consulta real ao banco: HTTP `200` com PostgreSQL disponível e `503` quando indisponível. |
| **1 · Captura pela API** | `POST /links` e `GET /links` | 0.3, 0.4 | URLs inválidas não são gravadas; capturas equivalentes não duplicam registros, mesmo em paralelo. |
| **2 · Captura pelo Telegram** | Long polling no grupo e tópico `Inbox` autorizados | 1 | Bot confirma `salvo` ou `já cadastrado` e só avança o offset após a gravação. |

## Rodar localmente

Pré-requisitos: Python 3.12+ com `venv` e `pip`, Docker com Compose v2 e `curl` para testar. Rode os comandos a partir da raiz do repositório.

```bash
cp .env.example .env
# Edite .env e substitua a senha de exemplo antes de iniciar o banco.
docker compose up -d --wait postgres

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .

alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Se a porta `5432` já estiver ocupada, altere `POSTGRES_PORT` no `.env`. A senha em `.env` é usada na criação do banco; mudar o arquivo depois não troca a senha de um volume já inicializado.

## Validar a base

Com a API rodando, execute em outro terminal (ative a `.venv` para usar o Alembic):

```bash
alembic current                    # deve mostrar 0001 (head)
alembic check                      # sem diferenças entre a migração e o modelo
curl -i http://127.0.0.1:8000/health # 200: banco disponível
docker compose stop postgres
curl -i http://127.0.0.1:8000/health # 503: banco indisponível
docker compose up -d --wait postgres
curl -i http://127.0.0.1:8000/health # 200 novamente, sem reiniciar a API
```

O `/health` executa `SELECT 1` com limite de três segundos. Ele verifica a conexão e não substitui `alembic current` para checar a versão da tabela.
