"""Builds ceps.db (SQLite) from IPEA padronizacao_cnefe parquets v0.4.1.

Source: https://github.com/ipeaGIT/padronizacao_cnefe/releases/tag/v0.4.1
Data origin: IBGE Censo 2022 — CNEFE.
"""

import sqlite3
import time
from pathlib import Path

import polars as pl

HERE = Path(__file__).parent
DB_PATH = HERE / "ceps.db"
MUNICIPIO_CEP = HERE / "municipio_cep.parquet"
MUNICIPIO_LOGRADOURO_CEP = HERE / "municipio_logradouro_cep.parquet"

SOURCE_VERSION = "ipea-padronizacao_cnefe v0.4.1 (2026-01-26)"
DATA_ORIGIN = "IBGE Censo 2022 CNEFE"


def main():
    if DB_PATH.exists():
        DB_PATH.unlink()
        print(f"removed existing {DB_PATH}")

    t0 = time.time()
    print("loading parquets...")
    mc = pl.read_parquet(MUNICIPIO_CEP)
    mlc = pl.read_parquet(MUNICIPIO_LOGRADOURO_CEP)
    print(f"  municipio_cep:            {mc.shape[0]:>10,} rows, {mc.shape[1]} cols")
    print(f"  municipio_logradouro_cep: {mlc.shape[0]:>10,} rows, {mlc.shape[1]} cols")

    print("opening sqlite...")
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA temp_store=MEMORY")

    print("creating cep table (one row per cep+municipio)...")
    conn.execute("""
        CREATE TABLE cep (
            cep              TEXT NOT NULL,
            estado           TEXT NOT NULL,
            municipio        TEXT NOT NULL,
            lat              REAL NOT NULL,
            lon              REAL NOT NULL,
            n_casos          INTEGER NOT NULL,
            desvio_metros    REAL,
            cod_setor        TEXT,
            endereco_completo TEXT,
            PRIMARY KEY (cep, municipio)
        )
    """)
    rows = (
        mc.select(["cep", "estado", "municipio", "lat", "lon", "n_casos", "desvio_metros", "cod_setor", "endereco_completo"])
          .iter_rows()
    )
    conn.executemany(
        "INSERT INTO cep VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()

    print("creating cep_logradouro table (one row per cep+logradouro+municipio)...")
    conn.execute("""
        CREATE TABLE cep_logradouro (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            cep              TEXT NOT NULL,
            estado           TEXT NOT NULL,
            municipio        TEXT NOT NULL,
            logradouro       TEXT NOT NULL,
            lat              REAL NOT NULL,
            lon              REAL NOT NULL,
            n_casos          INTEGER NOT NULL,
            desvio_metros    REAL,
            cod_setor        TEXT,
            endereco_completo TEXT
        )
    """)
    rows = (
        mlc.select(["cep", "estado", "municipio", "logradouro", "lat", "lon", "n_casos", "desvio_metros", "cod_setor", "endereco_completo"])
           .iter_rows()
    )
    conn.executemany(
        "INSERT INTO cep_logradouro (cep, estado, municipio, logradouro, lat, lon, n_casos, desvio_metros, cod_setor, endereco_completo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()

    print("creating indices...")
    conn.execute("CREATE INDEX idx_cep_estado ON cep(estado)")
    conn.execute("CREATE INDEX idx_cep_municipio ON cep(estado, municipio)")
    conn.execute("CREATE INDEX idx_cl_cep ON cep_logradouro(cep)")
    conn.execute("CREATE INDEX idx_cl_estado_municipio ON cep_logradouro(estado, municipio)")
    conn.execute("CREATE INDEX idx_cl_logradouro ON cep_logradouro(municipio, logradouro)")
    conn.commit()

    print("creating meta table...")
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.executemany("INSERT INTO meta VALUES (?, ?)", [
        ("source_version", SOURCE_VERSION),
        ("data_origin", DATA_ORIGIN),
        ("generated_at", time.strftime("%Y-%m-%dT%H:%M:%S%z")),
        ("cep_rows", str(mc.shape[0])),
        ("cep_logradouro_rows", str(mlc.shape[0])),
    ])
    conn.commit()

    print("running ANALYZE...")
    conn.execute("ANALYZE")
    conn.commit()

    size_mb = DB_PATH.stat().st_size / (1024 * 1024)
    elapsed = time.time() - t0
    print(f"\ndone in {elapsed:.1f}s — {DB_PATH.name} = {size_mb:.1f} MB")


if __name__ == "__main__":
    main()
