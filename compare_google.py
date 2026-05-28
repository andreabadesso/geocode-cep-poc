"""Compares lat/lng of CEPs between local SQLite (CNEFE) and Google Maps Geocoding API.

Reads a JSON list of CEPs, picks a random sample, queries Google for each,
computes haversine distance (in whole meters) to the local coord, and writes
a CSV with all rows plus prints a summary (mean, median, p95, bucket distribution).

Usage:
    export GOOGLE_MAPS_API_KEY=<your-key>
    python3 compare_google.py [--sample 500] [--seed 42] [--input file.json] [--output result.csv]

Cost: 500 requests × US$ 5/1000 ≈ US$ 2.50.
"""

import argparse
import csv
import json
import math
import os
import random
import sqlite3
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

HERE = Path(__file__).parent
DEFAULT_INPUT = HERE / "5000-last-geocode-locationiq-ceps-sp.json"
DEFAULT_DB = HERE / "ceps.db"
DEFAULT_OUTPUT = HERE / "compare_google_result.csv"

GOOGLE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
EARTH_RADIUS_M = 6371000.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters between two lat/lon points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return EARTH_RADIUS_M * 2 * math.asin(math.sqrt(a))


def format_cep(cep: str) -> str:
    """08090100 -> 08090-100. Already-formatted strings pass through."""
    cep = cep.strip()
    if "-" in cep:
        return cep
    return f"{cep[:5]}-{cep[5:]}"


def lookup_local(conn: sqlite3.Connection, cep: str) -> dict | None:
    """Lookup CEP locally. Tries exact match, then falls back to weighted centroid of same 5-digit prefix."""
    # 1) exact match
    row = conn.execute(
        "SELECT lat, lon, n_casos, desvio_metros, municipio FROM cep WHERE cep = ? LIMIT 1",
        (cep,),
    ).fetchone()
    if row:
        return {"lat": row[0], "lon": row[1], "n_casos": row[2],
                "desvio_m": row[3], "municipio": row[4], "source": "exact"}

    # 2) prefix fallback — weighted centroid of all CEPs with same 5-digit prefix
    prefix = cep.replace("-", "")[:5]
    row = conn.execute("""
        SELECT
            SUM(lat * n_casos) / SUM(n_casos) AS w_lat,
            SUM(lon * n_casos) / SUM(n_casos) AS w_lon,
            SUM(n_casos)                        AS total_casos,
            COUNT(*)                            AS n_ceps_prefix,
            MAX(municipio)                      AS sample_municipio
        FROM cep
        WHERE cep LIKE ?
    """, (prefix + "%",)).fetchone()
    if row and row[0] is not None:
        return {"lat": row[0], "lon": row[1], "n_casos": row[2],
                "desvio_m": None, "municipio": row[4], "source": f"prefix_{prefix}({row[3]})"}

    return None


def query_google(cep: str, api_key: str, session: requests.Session, strict: bool = False, retries: int = 2) -> dict:
    """Calls Google Maps Geocoding API for a CEP. strict=True adds components filter (more precise but more ZERO_RESULTS)."""
    params = {"address": cep + ", Brasil", "key": api_key}
    if strict:
        params["components"] = "country:BR|postal_code:" + cep.replace("-", "")
    for attempt in range(retries + 1):
        try:
            r = session.get(GOOGLE_URL, params=params, timeout=10)
            r.raise_for_status()
            data = r.json()
            status = data.get("status", "UNKNOWN")
            if status == "OK" and data.get("results"):
                top = data["results"][0]
                loc = top["geometry"]["location"]
                formatted = top.get("formatted_address", "")
                location_type = top["geometry"].get("location_type", "")
                types = top.get("types", [])

                # Detect Google's "I have no idea, here is the centroid of Brazil" fallback
                is_country_only = (
                    formatted.strip().lower() in ("brazil", "brasil")
                    or "country" in types
                    or (location_type == "APPROXIMATE" and len(top.get("address_components", [])) <= 1)
                )
                if is_country_only:
                    return {
                        "status": "INVALID_COUNTRY_FALLBACK",
                        "lat": None, "lon": None,
                        "formatted": formatted, "location_type": location_type,
                    }

                return {
                    "status": "OK",
                    "lat": loc["lat"],
                    "lon": loc["lng"],
                    "formatted": formatted,
                    "location_type": location_type,
                }
            return {"status": status, "lat": None, "lon": None, "formatted": "", "location_type": ""}
        except requests.RequestException as exc:
            if attempt == retries:
                return {"status": f"HTTP_ERROR:{type(exc).__name__}", "lat": None, "lon": None, "formatted": "", "location_type": ""}
            time.sleep(0.5 * (attempt + 1))
    return {"status": "EXHAUSTED", "lat": None, "lon": None, "formatted": "", "location_type": ""}


def bucket_of(meters: float) -> str:
    if meters < 100: return "0-100m"
    if meters < 500: return "100-500m"
    if meters < 1000: return "500m-1km"
    if meters < 5000: return "1-5km"
    if meters < 25000: return "5-25km"
    return ">25km"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    p.add_argument("--sample", type=int, default=500, help="number of CEPs to sample (0 = all)")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--strict", action="store_true", help="use components=postal_code filter on Google (more strict, more ZERO_RESULTS)")
    args = p.parse_args()

    api_key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if not api_key:
        sys.exit("ERROR: set GOOGLE_MAPS_API_KEY in your environment first.")

    print(f"loading CEPs from {args.input.name}...")
    raw = json.loads(args.input.read_text())
    ceps_all = [format_cep(c) for c in raw]
    print(f"  {len(ceps_all):,} total")

    random.seed(args.seed)
    sample = random.sample(ceps_all, args.sample) if args.sample else ceps_all
    print(f"  sample: {len(sample):,} (seed={args.seed})")

    print(f"opening {args.db.name}...")
    conn = sqlite3.connect(args.db)
    # 1) pre-lookup all CEPs locally (single-threaded — fast and avoids sqlite/threads issues)
    print(f"local lookups for {len(sample)} CEPs...")
    locals_by_cep = {c: lookup_local(conn, c) for c in sample}
    conn.close()

    # 2) parallelize only the Google calls (the slow part)
    session = requests.Session()
    results = []
    t0 = time.time()
    done_count = 0

    def process(cep):
        local = locals_by_cep[cep]
        google = query_google(cep, api_key, session, strict=args.strict)
        distance = None
        if local and google.get("status") == "OK":
            distance = haversine_m(local["lat"], local["lon"], google["lat"], google["lon"])
        return {"cep": cep, "local": local, "google": google, "distance_m": distance}

    print(f"querying Google for {len(sample)} CEPs with {args.workers} workers...")
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = {ex.submit(process, c): c for c in sample}
        for fut in as_completed(futures):
            results.append(fut.result())
            done_count += 1
            if done_count % 50 == 0:
                elapsed = time.time() - t0
                rate = done_count / elapsed
                eta = (len(sample) - done_count) / rate if rate > 0 else 0
                print(f"  {done_count}/{len(sample)} ({rate:.1f}/s, eta {eta:.0f}s)")

    elapsed = time.time() - t0
    print(f"done in {elapsed:.1f}s")

    # sort: comparable first (by distance desc), then miss/fail at the end
    results.sort(key=lambda r: (-1 if r["distance_m"] is None else r["distance_m"] * -1))

    print(f"writing {args.output.name}...")
    with open(args.output, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "cep", "distance_m",
            "local_source", "local_municipio", "local_lat", "local_lon", "local_n_casos", "local_desvio_m",
            "google_status", "google_formatted", "google_location_type", "google_lat", "google_lon",
        ])
        for r in results:
            loc = r["local"] or {}
            ggl = r["google"]
            w.writerow([
                r["cep"],
                round(r["distance_m"]) if r["distance_m"] is not None else None,
                loc.get("source", "miss"),
                loc.get("municipio"),
                loc.get("lat"), loc.get("lon"), loc.get("n_casos"), loc.get("desvio_m"),
                ggl.get("status"), ggl.get("formatted"), ggl.get("location_type"),
                ggl.get("lat"), ggl.get("lon"),
            ])

    summary = build_summary(results, args)
    print(summary)

    summary_path = args.output.with_name(args.output.stem + "_summary.txt")
    summary_path.write_text(summary)

    print(f"\nfiles written:")
    print(f"  {args.output.resolve()}")
    print(f"  {summary_path.resolve()}")


def build_summary(results, args) -> str:
    """Builds the full summary as a string (for both print and file save)."""
    lines = []
    lines.append("=" * 60)
    lines.append("SUMMARY — local CNEFE vs Google Maps Geocoding")
    lines.append("=" * 60)
    lines.append(f"  generated_at         : {time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
    lines.append(f"  input                : {args.input.name}")
    lines.append(f"  sample size          : {args.sample if args.sample else 'ALL'}")
    lines.append(f"  seed                 : {args.seed}")
    lines.append(f"  google strict mode   : {args.strict}")
    lines.append("")

    total = len(results)
    exact = sum(1 for r in results if r["local"] and r["local"]["source"] == "exact")
    prefix = sum(1 for r in results if r["local"] and r["local"]["source"].startswith("prefix"))
    miss_local = sum(1 for r in results if r["local"] is None)
    google_invalid = sum(1 for r in results if r["google"].get("status") == "INVALID_COUNTRY_FALLBACK")
    google_zero = sum(1 for r in results if r["google"].get("status") == "ZERO_RESULTS")
    google_other_fail = sum(1 for r in results if r["google"].get("status") not in ("OK", "ZERO_RESULTS", "INVALID_COUNTRY_FALLBACK"))
    comparable = [r for r in results if r["distance_m"] is not None]
    distances = [r["distance_m"] for r in comparable]

    lines.append(f"  total processed              : {total}")
    lines.append(f"  local exact match            : {exact}")
    lines.append(f"  local prefix fallback        : {prefix}")
    lines.append(f"  local miss (no data)         : {miss_local}")
    lines.append(f"  google INVALID (centro BR)   : {google_invalid}")
    lines.append(f"  google ZERO_RESULTS          : {google_zero}")
    lines.append(f"  google other failure         : {google_other_fail}")
    lines.append(f"  COMPARABLE (real distances)  : {len(comparable)}")

    if not distances:
        lines.append("  no comparable rows — skipping distance stats")
        return "\n".join(lines)

    lines.append("")
    lines.append("  distance (meters):")
    lines.append(f"    mean    : {statistics.mean(distances):>10,.0f}")
    lines.append(f"    median  : {statistics.median(distances):>10,.0f}")
    lines.append(f"    p95     : {sorted(distances)[int(len(distances) * 0.95)]:>10,.0f}")
    lines.append(f"    max     : {max(distances):>10,.0f}")

    order = ["0-100m", "100-500m", "500m-1km", "1-5km", "5-25km", ">25km"]

    def dist_lines(label, dists):
        if not dists:
            return [f"  {label}: (no rows)"]
        b = {}
        for d in dists:
            b[bucket_of(d)] = b.get(bucket_of(d), 0) + 1
        out = ["", f"  distribution — {label} (n={len(dists)}):"]
        for bk in order:
            n = b.get(bk, 0)
            pct = 100 * n / len(dists)
            bar = "#" * int(pct / 2)
            out.append(f"    {bk:<10} {n:>5} ({pct:>5.1f}%) {bar}")
        return out

    lines.extend(dist_lines("ALL comparable", distances))

    exact_dist = [r["distance_m"] for r in comparable if r["local"]["source"] == "exact"]
    prefix_dist = [r["distance_m"] for r in comparable if r["local"]["source"].startswith("prefix")]
    lines.extend(dist_lines("EXACT match only", exact_dist))
    lines.extend(dist_lines("PREFIX fallback only", prefix_dist))

    return "\n".join(lines)


if __name__ == "__main__":
    main()
