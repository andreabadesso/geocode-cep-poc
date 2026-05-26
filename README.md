# geocode-ceps

Banco SQLite local com **lat/lon de todos os CEPs brasileiros**, derivado de dados oficiais do IBGE (CNEFE 2022) via padronização do IPEA.

Pensado como alternativa gratuita ao geocoder pago (LocationIQ/Google) para o caso de uso "dada uma string de CEP, retornar coordenada aproximada" — útil para ranquear PUDOs próximos, estimar distâncias, alimentar mapas, etc.

## Arquivos

| Arquivo | Tamanho | O que é |
|---|---|---|
| `ceps.db` | ~810 MB | SQLite com tabelas `cep`, `cep_logradouro`, `meta` |
| `municipio_cep.parquet` | 20 MB | Fonte IPEA (CEP por município) |
| `municipio_logradouro_cep.parquet` | 85 MB | Fonte IPEA (CEP por logradouro) |
| `build_sqlite.py` | — | Script que regenera `ceps.db` a partir dos parquets |
| `download_parquets.sh` | — | Baixa os parquets do IPEA (fonte) |
| `flake.nix` | — | Dev shell Nix (python3 + polars + pyarrow + sqlite + curl + jq) |
| `.gitignore` | — | Ignora parquets, `ceps.db` e `.venv/` |
| `.venv/` | — | Virtualenv alternativo, caso prefira pip a Nix |

## Ambiente de desenvolvimento

Duas opções equivalentes:

**Com Nix (recomendado se já usa):**

```bash
nix develop
# entra em shell com python3, polars, pyarrow, sqlite3, curl, jq prontos
```

**Com venv:**

```bash
source .venv/bin/activate
```

## Conteúdo do SQLite

### `cep` — uma linha por (CEP, município) — **928.913 linhas**

```
cep              TEXT       -- "08090-100"
estado           TEXT       -- "SP"
municipio        TEXT       -- "SAO PAULO"
lat              REAL       -- -23.479435
lon              REAL       -- -46.429872
n_casos          INTEGER    -- 88 (endereços no CNEFE que compõem essa coord)
desvio_metros    REAL       -- 99.9 (dispersão dos endereços ao redor do centroide)
cod_setor        TEXT       -- código IBGE do setor censitário
endereco_completo TEXT      -- "SAO PAULO - SP, 08090-100"

PRIMARY KEY (cep, municipio)
INDEX        idx_cep_estado (estado)
INDEX        idx_cep_municipio (estado, municipio)
```

### `cep_logradouro` — uma linha por (CEP, logradouro, município) — **3.035.632 linhas**

Mesmas colunas + `logradouro TEXT`. Útil quando o mesmo CEP cobre mais de uma rua (caso comum em CEPs gerais).

### `meta`
Versão da fonte, data de geração, contagens.

## Como usar

### Lookup direto (CLI)

```bash
sqlite3 ceps.db "SELECT lat, lon, n_casos, desvio_metros FROM cep WHERE cep = '08090-100';"
```

### Em Python

```python
import sqlite3
conn = sqlite3.connect("ceps.db")
row = conn.execute(
    "SELECT lat, lon, desvio_metros FROM cep WHERE cep = ?",
    ("08090-100",),
).fetchone()
# (-23.479435, -46.429872, 99.9)
```

### Em Node/TypeScript (better-sqlite3)

```ts
import Database from "better-sqlite3"
const db = new Database("ceps.db", { readonly: true })
const stmt = db.prepare("SELECT lat, lon, desvio_metros FROM cep WHERE cep = ?")
const row = stmt.get("08090-100")
// { lat: -23.479435, lon: -46.429872, desvio_metros: 99.9 }
```

## Precisão (distribuição de `desvio_metros`)

`desvio_metros` indica a dispersão dos endereços do CNEFE que formam o centroide do CEP — quanto menor, mais "concentrado" o CEP, e portanto mais confiável usar essa coordenada como proxy.

| Faixa de desvio | CEPs | % |
|---|---:|---:|
| 0 – 100 m | 425.396 | 45,8% |
| 100 – 500 m | 398.659 | 42,9% |
| 500 – 1.000 m | 50.606 | 5,4% |
| 1 – 5 km | 31.927 | 3,4% |
| > 5 km | 22.325 | 2,4% |

**88,7% dos CEPs têm precisão melhor que 500 metros** — adequado para ranqueamento de PUDOs próximos e cálculos de distância de média escala.

Os ~2,4% com desvio >5 km são tipicamente CEPs gerais de cidades inteiras (terminados em `-000`) ou faixas de CEP de áreas rurais extensas. Para esses, usar `cep_logradouro` quando o logradouro é conhecido dá precisão muito melhor.

## Validação contra casos reais (apresentação de geolocalização 2026-05-26)

| CEP | Endereço | Coord do SQLite | Coord Google (correta) | Diferença |
|---|---|---|---|---|
| 08090-100 | Rua Matilde Marchesi, SP | -23.4793 / -46.4298 | -23.4798 / -46.4299 | **~5 metros** |
| 01124-000 | Bom Retiro, São Paulo/SP | -23.5276 / -46.6331 | (São Paulo centro) | dentro do bairro |
| 03026-030 | Pari, São Paulo/SP | -23.5302 / -46.6091 | (São Paulo) | dentro do bairro |

Para comparação, o LocationIQ no caso 08090-100 retornava `-23.44814 / -46.750507` — ~35 km de distância da coord correta (rua errada). O SQLite local resolve o caso sem chamada externa.

## Limitações

- Cobertura: ~929k CEPs únicos. CEPs criados após o Censo 2022 (final da coleta em meados de 2022) **não estão**. Para CEPs novos, ainda precisa fallback para geocoder online.
- CEPs gerais (sufixo `-000`) de cidades grandes têm desvio alto — a coord aponta para o centro do município, não o bairro específico.
- Não substitui geocoder de **endereço completo** (rua + número) para fluxos onde precisão de metros importa (coleta, sameday). Para esses casos, este banco é proxy + validação, não fonte primária.

## Como regenerar (do zero)

```bash
# entrar no devShell (Nix) ou ativar venv
nix develop                    # ou: source .venv/bin/activate

# baixar parquets do IPEA (v0.4.1 por default)
./download_parquets.sh

# (opcional) baixar versão diferente
VERSION=v0.4.2 ./download_parquets.sh

# construir o SQLite
python3 build_sqlite.py
```

Tempo total numa conexão decente: ~30 segundos (download ~15s, build ~13s) num M-series. Tamanho do SQLite final: ~810 MB.

Se mudar a versão do release, atualize `SOURCE_VERSION` em `build_sqlite.py` antes de rodar.

## Origem dos dados

- **CNEFE 2022** (Cadastro Nacional de Endereços para Fins Estatísticos): coleta do IBGE no Censo Demográfico 2022, publicada em 14-jun-2024 no portal oficial do IBGE.
- **padronizacao_cnefe** (IPEA, v0.4.1, 26-jan-2026): processamento que limpa, deduplica e agrupa o CNEFE bruto em parquets compactos. Repositório: <https://github.com/ipeaGIT/padronizacao_cnefe>.

Licença dos dados: aberta (IBGE publica como dado público; IPEA distribui sob CC-BY).
