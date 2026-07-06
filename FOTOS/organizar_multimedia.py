# -*- coding: utf-8 -*-
"""
Organizador de fotos y videos por fecha de captura.

Recorre recursivamente una carpeta ORIGEN (incluyendo todas sus subcarpetas),
obtiene la fecha en que fue tomada/creada cada foto o video, y COPIA cada
archivo a una carpeta DESTINO organizada así:

    DESTINO\
        2023\
            01 - Enero\
                2023-01-15_14-30-22.jpg
            07 - Julio\
                2023-07-04_09-12-05.mp4
        2024\
            ...

- NUNCA elimina ni modifica los archivos de origen (solo copia).
- El nuevo nombre es la fecha de captura + la extensión original.
- Si dos archivos tienen la misma fecha exacta, se agrega un sufijo _1, _2...
- Si un archivo idéntico (mismo contenido) ya existe en destino, se omite.

Dependencias (opcionales pero recomendadas):
    pip install Pillow hachoir pillow-heif

    - Pillow      -> lee EXIF de fotos (fecha en que fue tomada)
    - hachoir     -> lee metadatos de videos (fecha de grabación)
    - pillow-heif -> soporte para fotos .heic/.heif de iPhone

Si falta alguna dependencia, el script sigue funcionando y usa la fecha
de modificación del archivo como respaldo.

Uso:
    python organizar_multimedia.py "C:\\ruta\\origen" "C:\\ruta\\destino"

O simplemente ejecutarlo sin argumentos y escribir las rutas cuando las pida:
    python organizar_multimedia.py
"""

import os
import sys
import shutil
import hashlib
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Dependencias opcionales
# ---------------------------------------------------------------------------
try:
    from PIL import Image
    from PIL.ExifTags import TAGS
    PIL_DISPONIBLE = True
except ImportError:
    PIL_DISPONIBLE = False

try:
    import pillow_heif
    pillow_heif.register_heif_opener()  # habilita .heic/.heif en Pillow
except ImportError:
    pass

try:
    from hachoir.parser import createParser
    from hachoir.metadata import extractMetadata
    from hachoir.core import config as hachoir_config
    hachoir_config.quiet = True  # oculta avisos internos de hachoir
    HACHOIR_DISPONIBLE = True
except ImportError:
    HACHOIR_DISPONIBLE = False

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
EXTENSIONES_FOTO = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp",
    ".heic", ".heif", ".raw", ".cr2", ".cr3", ".nef", ".arw", ".dng",
    ".orf", ".rw2",
}
EXTENSIONES_VIDEO = {
    ".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v", ".3gp", ".3g2",
    ".mts", ".m2ts", ".mpg", ".mpeg", ".webm", ".flv",
}

NOMBRES_MES = {
    1: "01 - Enero",    2: "02 - Febrero",  3: "03 - Marzo",
    4: "04 - Abril",    5: "05 - Mayo",     6: "06 - Junio",
    7: "07 - Julio",    8: "08 - Agosto",   9: "09 - Septiembre",
    10: "10 - Octubre", 11: "11 - Noviembre", 12: "12 - Diciembre",
}

# Etiquetas EXIF de fecha, en orden de preferencia
ETIQUETAS_EXIF_FECHA = ("DateTimeOriginal", "DateTimeDigitized", "DateTime")


# ---------------------------------------------------------------------------
# Obtención de la fecha de captura
# ---------------------------------------------------------------------------
def fecha_desde_exif(ruta: Path):
    """Fecha en que fue TOMADA una foto, leída del EXIF. None si no hay."""
    if not PIL_DISPONIBLE:
        return None
    try:
        with Image.open(ruta) as img:
            exif = img.getexif()
            if not exif:
                return None
            # Diccionario etiqueta -> valor (incluye el IFD Exif donde vive
            # DateTimeOriginal)
            datos = {}
            for tag_id, valor in exif.items():
                datos[TAGS.get(tag_id, tag_id)] = valor
            try:
                ifd_exif = exif.get_ifd(0x8769)
                for tag_id, valor in ifd_exif.items():
                    datos[TAGS.get(tag_id, tag_id)] = valor
            except Exception:
                pass

            for etiqueta in ETIQUETAS_EXIF_FECHA:
                valor = datos.get(etiqueta)
                if not valor:
                    continue
                texto = str(valor).strip()
                # Formato EXIF estándar: "2023:07:04 09:12:05"
                for formato in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
                    try:
                        return datetime.strptime(texto[:19], formato)
                    except ValueError:
                        continue
    except Exception:
        pass
    return None


def fecha_desde_video(ruta: Path):
    """Fecha de grabación de un video, leída de sus metadatos. None si no hay."""
    if not HACHOIR_DISPONIBLE:
        return None
    parser = None
    try:
        parser = createParser(str(ruta))
        if not parser:
            return None
        metadata = extractMetadata(parser)
        if not metadata:
            return None
        for clave in ("date_time_original", "creation_date"):
            if metadata.has(clave):
                valor = metadata.get(clave)
                if isinstance(valor, datetime):
                    # Algunas cámaras graban 1904-01-01 cuando no hay fecha real
                    if valor.year > 1970:
                        return valor.replace(tzinfo=None) if valor.tzinfo else valor
    except Exception:
        pass
    finally:
        if parser:
            try:
                parser.stream._input.close()
            except Exception:
                pass
    return None


def fecha_del_sistema(ruta: Path):
    """Respaldo: la fecha más antigua entre creación y modificación."""
    stat = ruta.stat()
    # En Windows st_ctime es la fecha de creación
    return datetime.fromtimestamp(min(stat.st_mtime, stat.st_ctime))


def obtener_fecha(ruta: Path, es_foto: bool):
    """Devuelve (fecha, origen_de_la_fecha) para un archivo multimedia."""
    if es_foto:
        fecha = fecha_desde_exif(ruta)
        if fecha:
            return fecha, "EXIF"
    else:
        fecha = fecha_desde_video(ruta)
        if fecha:
            return fecha, "metadatos"
    return fecha_del_sistema(ruta), "fecha del archivo"


# ---------------------------------------------------------------------------
# Copia con nombre nuevo
# ---------------------------------------------------------------------------
def hash_archivo(ruta: Path):
    """Hash MD5 del contenido, para detectar duplicados exactos."""
    h = hashlib.md5()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloque)
    return h.hexdigest()


def ruta_destino_disponible(carpeta: Path, base: str, extension: str, origen: Path):
    """
    Devuelve la ruta destino final, o None si un archivo con el mismo
    contenido ya existe ahí (para no duplicar).
    """
    candidata = carpeta / f"{base}{extension}"
    contador = 0
    hash_origen = None
    while candidata.exists():
        if candidata.stat().st_size == origen.stat().st_size:
            if hash_origen is None:
                hash_origen = hash_archivo(origen)
            if hash_archivo(candidata) == hash_origen:
                return None  # ya existe una copia idéntica
        contador += 1
        candidata = carpeta / f"{base}_{contador}{extension}"
    return candidata


def organizar(origen: Path, destino: Path):
    total = copiados = omitidos = errores = 0

    for carpeta_actual, _subcarpetas, archivos in os.walk(origen):
        for nombre in archivos:
            ruta = Path(carpeta_actual) / nombre
            extension = ruta.suffix.lower()

            es_foto = extension in EXTENSIONES_FOTO
            es_video = extension in EXTENSIONES_VIDEO
            if not (es_foto or es_video):
                continue  # no es multimedia, se ignora

            total += 1
            try:
                fecha, fuente = obtener_fecha(ruta, es_foto)

                carpeta_final = destino / str(fecha.year) / NOMBRES_MES[fecha.month]
                carpeta_final.mkdir(parents=True, exist_ok=True)

                nombre_base = fecha.strftime("%Y-%m-%d_%H-%M-%S")
                ruta_final = ruta_destino_disponible(
                    carpeta_final, nombre_base, extension, ruta
                )

                if ruta_final is None:
                    omitidos += 1
                    print(f"  [OMITIDO]  {ruta}  (copia idéntica ya existe)")
                    continue

                shutil.copy2(ruta, ruta_final)  # copy2 conserva fechas
                copiados += 1
                print(f"  [OK] {ruta.name}  ->  "
                      f"{ruta_final.relative_to(destino)}  ({fuente})")

            except Exception as e:
                errores += 1
                print(f"  [ERROR] {ruta}: {e}")

    print()
    print("=" * 60)
    print(f"Archivos multimedia encontrados : {total}")
    print(f"Copiados a destino              : {copiados}")
    print(f"Omitidos (duplicados exactos)   : {omitidos}")
    print(f"Errores                         : {errores}")
    print("Los archivos de origen NO fueron modificados ni eliminados.")
    print("=" * 60)


# ---------------------------------------------------------------------------
# Punto de entrada
# ---------------------------------------------------------------------------
def main():
    if len(sys.argv) >= 3:
        origen = Path(sys.argv[1])
        destino = Path(sys.argv[2])
    else:
        origen = Path(input("Carpeta ORIGEN  (donde están las fotos/videos): ").strip().strip('"'))
        destino = Path(input("Carpeta DESTINO (donde se creará el árbol año/mes): ").strip().strip('"'))

    if not origen.is_dir():
        print(f"ERROR: la carpeta origen no existe: {origen}")
        sys.exit(1)
    if origen.resolve() == destino.resolve():
        print("ERROR: origen y destino no pueden ser la misma carpeta.")
        sys.exit(1)
    if destino.resolve() in origen.resolve().parents or destino.resolve() == origen.resolve():
        pass  # destino fuera de origen: ok
    if origen.resolve() in destino.resolve().parents:
        print("ERROR: el destino no puede estar dentro de la carpeta origen.")
        sys.exit(1)

    destino.mkdir(parents=True, exist_ok=True)

    if not PIL_DISPONIBLE:
        print("AVISO: Pillow no está instalado (pip install Pillow).")
        print("       Para las fotos se usará la fecha del archivo, no el EXIF.\n")
    if not HACHOIR_DISPONIBLE:
        print("AVISO: hachoir no está instalado (pip install hachoir).")
        print("       Para los videos se usará la fecha del archivo.\n")

    print(f"Origen : {origen}")
    print(f"Destino: {destino}")
    print("-" * 60)
    organizar(origen, destino)


if __name__ == "__main__":
    main()
