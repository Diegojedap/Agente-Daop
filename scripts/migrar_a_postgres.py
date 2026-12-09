"""Copia los datos del Agente de SQLite a PostgreSQL (una sola vez, al migrar).

    python -m scripts.migrar_a_postgres --origen sqlite:///instance/jarvis.db \\
        --destino postgresql://usuario:clave@host:5432/daop_agente

- El destino debe estar vacío: crea las tablas y se niega a continuar si ya tienen filas.
- Conserva los IDs (los enlaces y las conversaciones siguen valiendo) y ajusta las
  secuencias de PostgreSQL para que los nuevos registros no choquen.
- Columnas que el SQLite antiguo no tenga quedan con su valor por defecto.
- Todo en una transacción: si algo falla, el destino queda como estaba.
- Al final compara el número de filas de cada tabla.

Detén la app (o ponla en mantenimiento) mientras se copia para no perder mensajes.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.db import db, url_bd  # noqa: E402

# Orden por claves foráneas: primero las tablas referenciadas
TABLAS = ("tenants", "users", "conversations", "messages")
LOTE = 1000


def _convertir(columna, valor):
    """SQLite guarda booleanos como 0/1; PostgreSQL exige boolean."""
    if valor is not None and columna.type.python_type is bool:
        return bool(valor)
    return valor


def migrar(url_origen: str, url_destino: str, salida=print) -> dict[str, int]:
    origen = create_engine(url_bd(url_origen))
    destino = create_engine(url_bd(url_destino))
    if not destino.url.drivername.startswith("postgresql"):
        raise ValueError("El destino debe ser PostgreSQL.")
    metadata = db.Model.metadata
    try:
        insp_origen = inspect(origen)
        metadata.create_all(destino)
        copiadas: dict[str, int] = {}
        with origen.connect() as o, destino.begin() as d:
            for nombre in TABLAS:
                tabla = metadata.tables[nombre]
                if d.execute(select(func.count()).select_from(tabla)).scalar():
                    raise ValueError(f"La tabla {nombre} del destino ya tiene datos.")
                if not insp_origen.has_table(nombre):
                    copiadas[nombre] = 0
                    continue
                en_origen = {c["name"] for c in insp_origen.get_columns(nombre)}
                columnas = [c for c in tabla.columns if c.name in en_origen]
                total = 0
                resultado = o.execute(select(*columnas).order_by(tabla.c.id))
                while filas := resultado.fetchmany(LOTE):
                    d.execute(tabla.insert(), [
                        {c.name: _convertir(c, v) for c, v in zip(columnas, fila, strict=True)}
                        for fila in filas
                    ])
                    total += len(filas)
                copiadas[nombre] = total
                # Los IDs se copiaron tal cual: la secuencia debe seguir después del mayor
                d.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{nombre}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {nombre}), 0) + 1, false)"
                ))
                salida(f"{nombre}: {total} filas")
            # Verificación dentro de la misma transacción: si no cuadra, no se confirma
            for nombre, total in copiadas.items():
                en_destino = d.execute(
                    select(func.count()).select_from(metadata.tables[nombre])
                ).scalar()
                if en_destino != total:
                    raise RuntimeError(f"{nombre}: {total} en origen y {en_destino} en destino")
        return copiadas
    finally:
        origen.dispose()
        destino.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--origen", required=True, help="URL de SQLite (sqlite:///ruta.db)")
    parser.add_argument("--destino", required=True, help="URL de PostgreSQL")
    args = parser.parse_args(argv)
    try:
        copiadas = migrar(args.origen, args.destino)
    except (ValueError, RuntimeError) as exc:
        print(f"Migración cancelada: {exc}", file=sys.stderr)
        return 1
    print(f"Listo: {sum(copiadas.values())} filas copiadas. "
          "Apunta DATABASE_URL al destino y arranca la app.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
