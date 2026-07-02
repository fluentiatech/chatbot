# corpus/ — aquí van los .txt para embeber

Suelta tus ficheros `.txt` (o `.md`) dentro de la **subcarpeta del tipo** que
corresponda. El nombre de la subcarpeta = `source_type`. Cada fichero = un
documento.

```
corpus/
├── historia/       # fundación, hitos, palmarés        (evergreen)
├── estadio/        # Carlos Belmonte, aforo, accesos    (evergreen)
├── normativa/      # abonos, precios, tienda            (evergreen)
├── faq/            # preguntas frecuentes               (evergreen)
├── jugador/        # fichas de jugadores                (por temporada)
├── plantilla/      # composición del equipo             (por temporada)
├── clasificacion/  # posición, puntos                   (volátil)
├── partido/        # crónicas, resultados, árbitro      (volátil)
└── noticia/        # comunicados, fichajes, actualidad  (volátil)
```

## Formato del fichero

Lo más simple: solo el texto. El **nombre del fichero** se usa como título.

```
abono_tribuna.txt   ->  título "abono tribuna", source_type según la carpeta
```

### Metadatos opcionales (frontmatter)

Si quieres precisar temporada, fecha o metadatos, pon un bloque al principio
entre `---`:

```
---
title: Campaña de abonos 2025-26
season: 2025-26
event_date: 2025-09-14
source_url: https://albacetebalompie.es/abonos
meta.competicion: LaLiga Hypermotion
meta.rival: Mirandés
meta.resultado: 1-2
meta.local: true
---
El abono de Tribuna cuesta 320 euros para la temporada completa...
```

- `title`, `season`, `event_date`, `source_url` → campos del documento.
- Cualquier `meta.X` → va al JSONB de metadatos (validado por tipo, §2.4).
- Para **partido** y **jugador** hay campos esperados (ver `domain/metadata_schemas.py`).

## Cómo embeber

```bash
python -m ia_del_alba.scripts.ingest_files
```

Es **idempotente**: reejecutar no duplica (hash de contenido, §4.2). Si editas
un .txt y lo vuelves a pasar, se reindexa ese documento.
```
