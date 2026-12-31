# LinkFlow

Serviço pessoal e local para capturar links pelo Telegram, salvá-los no PostgreSQL e organizar a triagem. O worker do Telegram e a API local usam o mesmo serviço de captura, e a API permite listar os links salvos. A integração com o Obsidian fica para uma etapa seguinte.

## Grade de desenvolvimento

| Etapa | Entrega | Depende de | Critério de aceite |
| --- | --- | --- | --- |
| **0.1 · Configuração** | `.gitignore`, `.env.example` e `pyproject.toml` | — | Dependências instaláveis; `.env` e artefatos locais ignorados; variáveis do Telegram apenas reservadas. |
| **0.2 · Banco local** | `docker-compose.yml` só com PostgreSQL | 0.1 | Banco acessível apenas via loopback no host e dados persistidos em volume. |
| **0.3 · Esquema inicial** | Alembic e tabela `links` | 0.2 | Migração aplica em banco vazio; tabela tem UUID, URL única, domínio, status inicial `inbox` e data de captura. |
| **0.4 · Saúde da API** | FastAPI com `GET /health` | 0.2 | Consulta real ao banco: HTTP `200` com PostgreSQL disponível e `503` quando indisponível. |
| **1 · Captura pela API** | `POST /links` e `GET /links` | 0.3, 0.4 | URLs inválidas não são gravadas; capturas equivalentes não duplicam registros, mesmo em paralelo. |
| **2 · Captura pelo Telegram** | Long polling no grupo e tópico `Inbox` autorizados | 1 | Bot confirma `salvo` ou `já cadastrado` e não avança o offset de uma mensagem válida até concluir todas as gravações. |

## Rodar localmente

Pré-requisitos: Python 3.12+ com `venv` e `pip`, Docker com Compose v2 e `curl` para testar. Rode os comandos a partir da raiz do repositório.

```bash
test -e .env || cp .env.example .env
# Edite .env e substitua a senha de exemplo antes de iniciar o banco.
docker compose up -d --wait postgres

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .

alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Se a porta `5432` já estiver ocupada, altere `POSTGRES_PORT` no `.env`. A senha em `.env` é usada na criação do banco; mudar o arquivo depois não troca a senha de um volume já inicializado.

**No NixOS:** se o `greenlet` não carregar por falta de `libstdc++.so.6`, use o `shell.nix` da raiz. Ele fornece a biblioteca ao ambiente virtual, sem alterar o sistema. Com `.venv` criada e PostgreSQL iniciado:

```bash
nix-shell --run '.venv/bin/alembic upgrade head && .venv/bin/python -m app.bot'
```

Para rodar só a API no NixOS, use `nix-shell --run '.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000'`.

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

## Capturar e listar links

```bash
curl -i http://127.0.0.1:8000/links \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://EXAMPLE.com:443/artigo?id=42&utm_source=teste#intro"}'

curl -i http://127.0.0.1:8000/links \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com/artigo?id=42#intro"}'

curl 'http://127.0.0.1:8000/links?limit=10&offset=0'
```

- `POST /links` retorna `201` na primeira captura e `200` com o mesmo registro se a URL já estiver cadastrada. O registro contém `id`, `url`, `domain`, `status` e `created_at`. Uma URL inválida retorna `422` e não é gravada.
- `GET /links` retorna uma lista do mais recente para o mais antigo. `limit` é `50` por padrão (máximo `100`) e `offset` começa em `0`.
- A captura não acessa o destino. Aceita URLs HTTP(S) sem usuário ou senha, normaliza host e porta padrão e remove os parâmetros de rastreio conhecidos `utm_source`, `utm_medium`, `utm_campaign`, `utm_term`, `utm_content` e `utm_id`. Preserva caminhos, fragmentos e a ordem e a codificação dos demais parâmetros. Se detectar parâmetros comuns de assinatura ou token, mantém a consulta inteira. A URL normalizada tem limite de 2.048 bytes.

## Rodar o bot do Telegram

No `.env` da raiz, preencha `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` e `TELEGRAM_INBOX_TOPIC_ID`. Use `1` quando o Inbox for o tópico **General**, mesmo se estiver renomeado. O bot precisa participar do grupo e poder ler mensagens comuns (modo de privacidade desativado no `@BotFather`). Não use webhook ou outro consumidor de `getUpdates` para o mesmo bot.

No Linux, rode da raiz do repositório, com o ambiente virtual ativo:

```bash
python -m pip install -e .
docker compose up -d --wait postgres
alembic upgrade head
python -m app.bot
```

O worker roda separado da API e pode ser encerrado com `Ctrl+C`. Envia a confirmação como resposta à mensagem original. Se houver vários links, grava em ordem, um por transação, e responde com uma contagem única ao terminar. Se o banco falhar no meio, tenta a mensagem novamente sem duplicar os links que já foram gravados. Se apenas o envio da resposta falhar, registra o erro e segue para a próxima mensagem.

Para validar no grupo real, envie uma URL nova no Inbox e confira `salvo`; reenvie a mesma e confira `já cadastrado`. Use `GET /links` para conferir que só há um registro. Em outro tópico, envie uma URL diferente e confira que não há resposta nem registro. Para testar a retomada no ambiente local, mantenha o worker ligado, pare o PostgreSQL com `docker compose stop postgres`, envie um link novo no Inbox e confira que só chega confirmação após `docker compose up -d --wait postgres`.

## Rodar os testes

```bash
python -m pip install -e '.[test]'
python -m pytest
```

Para incluir os testes de integração, use um PostgreSQL separado na porta `55432` (ou escolha outra porta livre). Execute o bloco abaixo na raiz do repositório, com a `.venv` ativa. Ao sair, o bloco remove o volume do projeto de teste `linkflow-api-test`.

```bash
(
  set -e
  export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=55432
  export POSTGRES_DB=linkflow_test POSTGRES_USER=linkflow
  export POSTGRES_PASSWORD=senha-local-de-teste LINKFLOW_TEST_POSTGRES=1

  docker compose --env-file .env.example -p linkflow-api-test up -d --wait postgres
  trap 'docker compose --env-file .env.example -p linkflow-api-test down --volumes' EXIT
  alembic upgrade head
  python -m pytest
)
```
