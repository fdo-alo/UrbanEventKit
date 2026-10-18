# Auditoría técnica de UrbanRiskKit

Implementación del 17 de octubre de 2026. Orden de trabajo: 0–4, pruebas; 5–6, pruebas; 7–10, pruebas de integración y empaquetado.

## Diagnóstico antes de modificar

- Defectos confirmados: fuga de etiquetas futuras en ambos holdouts mensuales; rutas de salida aceptadas por el motor pero exigidas explícitamente por el dashboard; redirección global de stdout/stderr de trabajos; lectura meteorológica relativa al directorio de ejecución.
- Comportamiento ya correcto: `apply_row_filters` rechazaba columnas inexistentes. Se conservó la selección de filas válidas y se mejoró la explicación.
- Mejoras de diseño: reportes de preparación, manifiestos de vigencia, propuestas temporales y advertencias de cobertura.
- Mejoras metodológicas opcionales: benchmarks por frecuencia y comparación con/sin assets. No se alteró la fórmula heurística ni se incorporaron modelos nuevos.
- QGIS es una integración futura: se mantiene la API Python reutilizable y el registry; no se implementó un proveedor QGIS.

## 0. Fuga temporal del holdout mensual

**Archivos:** `modeling.py`, `experimental/model_experiments.py`, `tests/test_audit.py`.

La selección por `cutoff_date <= train_end_date` aceptaba etiquetas aún desconocidas. Las tablas nuevas incluyen `future_window_end`, calculado con `temporal_target_end`, que ya preservaba los finales de mes. `split_monthly_holdout` exige que toda etiqueta de entrenamiento termine como máximo en el límite de información. Ambos evaluadores y las ablaciones comparten esta función. Las tablas antiguas con `future_window_months` calculan el final sin aproximaciones de días; si no hay ninguna metainformación del horizonte, la ejecución exige reconstruir la tabla. Una columna de final inconsistente con el horizonte también falla.

**Pruebas:** `test_calendar_window_purge`, `test_both_evaluators_use_purged_training`. Para 31/12/2023 y tres meses: último corte 30/09/2023, último objetivo 31/12/2023, primer corte de prueba 31/01/2024. Se prueban ambos evaluadores con entrenadores controlados para inspeccionar las filas recibidas.

**YAML/UI:** no hay claves nuevas obligatorias. CSV de métricas: `last_train_cutoff`, `last_train_target_end`, `first_test_cutoff`, horizonte y último objetivo de prueba.

**Historia:** repetir evaluación mensual y ablaciones; las métricas anteriores pueden ser optimistas. Las características históricas conservan su construcción actual.

## 1. Filtros sobre columnas de origen

**Archivos:** `cleaning.py`, `io.py`, `tests/test_audit.py`; pruebas previas de normalización conservadas.

No se confirmó silencio ante columnas inexistentes: ya existía un `ValueError`. Ahora el error explica que `row_filters` se ejecuta **antes** de `column_map` y que debe utilizar el nombre original. Este texto llega al preview y al registro de errores del dashboard.

Orden: lectura → filtros de origen → mapeo de columnas → limpieza configurada con nombres canónicos → mapas de valores y constantes → metadatos → fechas → geometría → coerción y normalizaciones numéricas → limpieza espacial → validación final → exportación. La lectura CSV por bloques, si se solicita, aplica el mismo filtro antes de concatenar; el normalizador lo vuelve a validar.

**Pruebas:** `test_filter_original_columns_and_error_guidance`, prueba previa `test_row_filters_and_cleanup_use_source_then_canonical_columns`, `test_chunked_read_counts_original_rows_before_early_filters`.

**YAML/UI:** los filtros válidos conservan sus nombres de origen. **Historia:** no requiere repetir un resultado con filtros válidos; revisar cualquier adaptación cuyo filtro estuviera mal configurado.

## 2. Reportes de preparación

**Archivos:** `preparation.py`, `cleaning.py`, `geo_cleaning.py`, `pipelines/sf_drainage.py`, `status.py`, `dashboard/templates/city.html`, `tests/test_audit.py`.

Se añadió contabilidad de entrada, filas tras filtros, limpieza configurada, fechas inválidas, geometrías inválidas, exclusión por bounds y filas finales; también CRS, rango temporal, transformaciones y advertencias. Las fechas obligatorias inválidas y geometrías inválidas se descartan con cuenta explícita. El reproyectado se comprueba nuevamente. La exclusión geográfica se refiere a los `bounds` configurados; no se introdujo un recorte nuevo por polígono administrativo.

Se cuentan filas exactamente duplicadas y registros distintos que comparten ID. Compartir ID no prueba duplicidad ni validez: el reporte exige interpretar la semántica de la fuente. Solo la limpieza `drop_duplicates` configurada elimina duplicados.

JSON por dataset y ejecución: `outputs/reports/<ciudad>/preparation/<dataset>/<run_id>.json`; resumen más reciente en `preparation/<dataset>.json`. Un fallo conserva un reporte `status: error`; las pérdidas superiores al 50% generan advertencia. El dashboard muestra los resúmenes y distingue advertencias de errores.

**Pruebas:** `test_preparation_accounting_and_failure_report`, integración pequeña completa. **YAML:** no requiere cambios. **Historia:** reconstruir intermediate para obtener trazabilidad; podrían cambiar resultados si había fechas o geometrías inválidas.

## 3. Vigencia y manifiestos

**Archivos:** `manifests.py`, `workflows.py`, `export.py`, `io.py`, `status.py`, dashboard HTML/JS/CSS y entradas core/experimental/CLI; `tests/test_audit.py`.

Los workflows del registry registran estado, huella del código fuente Python, configuración metodológica, opciones, dependencias, rutas efectivas, versiones de Python/bibliotecas y archivos publicados. La identidad de fuentes grandes utiliza ruta absoluta, tamaño y mtime en nanosegundos: evita releer gigabytes para consultar estado. No es un hash del contenido; un cambio que preserve deliberadamente tamaño y mtime no se detecta.

Los cambios relevantes invalidan el workflow y sus descendientes. Los resultados existentes sin manifiesto verificable aparecen como `Stale`, sin borrarse. Cambiar títulos/descripciones no invalida la preparación. Los outputs aún vigentes se omiten al ejecutar sin forzar. Los archivos producidos adicionales, incluidos los GeoPackages de ablación, se registran y comprueban. Se detecta un cambio de fuentes/configuración ocurrido durante el cálculo.

Manifiestos: `outputs/reports/<ciudad>/manifests/<workflow>.json`. JSON, CSV, GeoPackage y descargas se publican por reemplazo atómico de un temporal en el mismo directorio. Un GeoPackage conserva sus otras capas. El conjunto de archivos de un workflow no es una transacción única: su manifiesto debe estar completo y válido para presentarlo como vigente.

**Pruebas:** `test_manifest_changes_filters_but_not_display_name`, `test_managed_execution_skips_current_and_marks_descendants_stale`, `test_atomic_exports_preserve_existing_files_on_failure`, integración completa que cambia un filtro y verifica estados y artefactos `Stale`.

**YAML/UI:** checkbox de reconstrucción forzada; `--overwrite` fuerza los pasos seleccionados y permite redescargar. Las funciones de bajo nivel siguen disponibles, pero la trazabilidad gestionada se obtiene mediante `run_workflow_step`, CLI y dashboard.

**Historia:** los outputs antiguos no se eliminan, pero necesitan una reconstrucción solicitada para adquirir procedencia verificable. Ninguna consulta de estado reconstruye automáticamente.

## 4. Rutas predeterminadas

**Archivos:** `pipeline_config.py`, `status.py`, `tests/test_workflows_and_status.py`, `tests/test_audit.py`.

`ARTIFACT_DEFAULTS` y `effective_artifact_paths` centralizan las rutas de los workflows. `get_pipeline_path` utiliza ese mismo registro, respetando siempre el valor explícito. Motor, dashboard y descubrimiento coinciden; ya no se exige escribir todas las rutas mensuales/ablación.

Defaults: GeoPackages bajo `data_intermediate/<ciudad>` o `data_processed/<ciudad>`; CSV bajo `outputs/reports/<ciudad>`. El CSV baseline sin ruta explícita también queda separado por ciudad; los YAML actuales con rutas explícitas conservan su destino.

**Pruebas:** `test_engine_dashboard_defaults_agree_and_explicit_wins` y actualización de las expectativas de disponibilidad. **YAML:** se pueden omitir rutas predecibles. **Historia:** ningún archivo se mueve; comprobar el nuevo destino si antes se utilizaba el fallback global del CSV baseline.

## 5. Propuestas temporales

**Archivos:** `temporal.py`, `experimental/pipeline_runs.py`, `experimental/ablation.py`, `workflows.py`, `status.py`, dashboard app/jobs/HTML/JS, `tests/test_audit.py`.

Se eliminan los defaults de años fijos de la construcción mensual. Se utiliza la cobertura normalizada: por defecto, un año de historia antes del primer corte, horizonte de tres meses, al menos doce cortes admisibles de entrenamiento y el año más reciente con doce cortes de prueba completos. Si no hay cobertura suficiente para esa propuesta, se explica el motivo; el usuario puede proporcionar parámetros revisados. Los parámetros explícitos existentes se conservan y se validan; no se crean cortes con objetivos fuera de la cobertura observada.

El dashboard propone tras preparar intermediate y permite editar inicio, fin, horizonte, límite de información y año de prueba. Los campos vacíos solicitan propuesta. El motor verifica nuevamente los datos completos al ejecutar. Opciones de ejecución no reescriben el YAML.

Valores efectivos, cobertura y cortes quedan en `outputs/reports/<ciudad>/monthly_parameters.json`, registrado como artefacto del workflow. La evaluación y ablación reutilizan estos valores y los overrides actuales. El inicio/fin efectivo puede acortarse a los cortes completos disponibles.

**Pruebas:** `test_proposed_windows_are_complete_and_training_is_purged`, `test_explicit_yaml_parameters_are_respected`, `test_dashboard_accepts_only_valid_monthly_parameters`, integración completa.

**Historia:** reconstruir monthly si se quiere adoptar la propuesta o completar su metadata; repetir evaluación tras cambiar cortes. La fecha máxima de un evento es un límite observado conservador, no prueba de exhaustividad de la fuente.

## 6. Cobertura y anomalías

**Archivos:** `temporal.py`, `preparation.py`, `pipelines/sf_drainage.py`, dashboard HTML; `tests/test_audit.py`.

Se cuentan meses y años, incluyendo meses vacíos intermedios. Se señalan meses con menos del 20% de la mediana de sus vecinos si esa mediana tiene al menos diez registros y desviaciones robustas superiores a seis MAD escaladas. Los meses de los extremos pueden ser parciales. Las advertencias no eliminan registros ni bloquean por sí mismas el backtesting.

Los reportes de preparación y monthly incluyen cobertura; baseline escribe un `.coverage.json` junto a su CSV y muestra advertencias antes del cálculo. El dashboard permite revisarlas antes de ejecutar. Sin metadatos de exhaustividad de la fuente, un cero se describe como ausencia de registros, no como ausencia demostrada de incidentes. No se afirmó que los periodos de CDMX fueran erróneos.

**Prueba:** `test_empty_and_low_months_warn_without_removal`, con un mes vacío y otro de 19 registros rodeado de meses de 200. **YAML:** sin cambios obligatorios. **Historia:** generar reportes para revisar confiabilidad; no se recalcularon métricas reales ni se descartaron periodos.

## 7. Benchmarks de priorización

**Archivos:** `modeling.py`, `experimental/pipeline_runs.py`, `tests/test_audit.py`.

`evaluate_prioritization_benchmarks` compara índice heurístico, frecuencia total histórica y frecuencia del último año usando exactamente las mismas celdas, cortes, objetivos y fracciones Top-K. Se conservan Capture y lift existentes. Se añade delta de Capture frente a frecuencia histórica. Los empates de score mantienen estable el orden de entrada; no cambia la fórmula del score ni del lift.

El CSV baseline añade `method` y `score_column`; por cada escenario hay ahora tres métodos. Monthly escribe `monthly_prioritization_benchmarks.csv` junto al CSV de clasificación, evaluado por corte (no mezclando meses al seleccionar las celdas).

**Pruebas:** `test_benchmarks_share_cells_targets_and_cutoffs`, integración completa. **YAML:** no hay claves nuevas. **Historia:** repetir baseline/evaluación para obtener comparaciones; consumidores de CSV deben seleccionar `method` antes de resumir.

## 8. Ablación opcional de assets

**Archivos:** `experimental/ablation.py`, `status.py`, `tests/test_audit.py`.

Cuando la tabla contiene assets se añaden `events_only` y `events_plus_assets`. Solo cambia la lista de predictores: `asset_count`, `asset_density` y `event_per_asset` están excluidos del primer grupo; filas, objetivos, cortes y modelos se mantienen. Se registran las columnas efectivas. Las referencias heurísticas permanecen idénticas entre experimentos; la comparación de aporte de predictores corresponde a cada modelo entrenado.

Los grupos opcionales de weather/auxiliary que producen listas idénticas se ejecutan una sola vez. Assets permiten habilitar una comparación aunque no exista weather/auxiliary. SF es compatible; no se ejecutó un experimento masivo de SF ni se concluyó que los assets mejoren el ranking.

**Pruebas:** `test_asset_ablation_excludes_all_asset_predictors`, pruebas de ambos perfiles. **YAML/UI:** fuente de assets existente, sin obligatoriedad nueva. **Historia:** ejecutar ablation para medir el aporte; no inferir causalidad ni dirección del riesgo.

## 9. Interpretación de scores

**Archivos:** `experimental/model_experiments.py`, `dashboard/templates/city.html`, esta documentación.

- `risk_score_baseline`: índice heurístico de prioridad normalizado, sin unidades de probabilidad o pérdida esperada.
- Clasificadores: estimación de probabilidad de la clase objetivo definida para la ventana; no se presupone calibración. Un hotspot futuro no equivale necesariamente a cualquier incidente.
- Regresores de conteo: conteo estimado durante la ventana futura.
- Top-K Capture: proporción de eventos futuros capturados por las celdas seleccionadas. Lift: comparación con la referencia aleatoria conservada.

El dashboard expone estas distinciones. Las métricas mensuales incluyen `prediction_kind`, horizonte y fechas; regresión marca `count_error_comparable=False` para la referencia heurística. Por compatibilidad se mantienen sus columnas históricas de MAE/deviance, pero no deben interpretarse como errores de un estimador de conteo: el índice tiene otras unidades.

**Pruebas:** render del dashboard y pruebas de ambos evaluadores. **YAML:** ninguno. **Historia:** no se cambia la fórmula; reinterpretar los índices existentes según el fenómeno y horizonte analizados.

## 10. Robustez y portabilidad

**Archivos:** `dashboard/jobs.py`, `dashboard/app.py`, `dashboard/static/app.js`, `dashboard/templates/city.html`, `worker.py`, `pipeline_config.py`, `status.py`, `weather.py`, `io.py`, `cleaning.py`, `pyproject.toml`, `main.py`, `tests/test_audit.py`.

Los trabajos utilizan procesos separados con stdout/stderr propios. Se rechazan trabajos activos de la misma configuración y conflictos de rutas de salida; ciudades independientes pueden ejecutarse a la vez. El botón/API de cancelación termina el worker. Un pipe de supervisión cierra el worker si desaparece el dashboard. Los snapshots JSON en `outputs/jobs` recuperan el estado como `interrupted`; una nueva ejecución reutiliza etapas con manifiesto válido, sin reanudar a mitad de un archivo.

Las rutas de fuentes, outputs y estado se resuelven según el proyecto dueño del YAML. Weather también usa ese resolvedor. Para aplicaciones instaladas se usa el proyecto activo o `URBANRISKKIT_PROJECT_ROOT`, conservando el fallback de checkout. Se añadió configuración explícita de build setuptools y se verificó un wheel con esquemas y recursos del dashboard.

La descarga escribe en streaming. `csv_chunksize` optativo permite filtrar temprano por bloques; `read_columns` permite proyectar columnas. Se conserva la lectura CSV habitual por defecto para no alterar su inferencia de tipos. Las transformaciones globales y la deduplicación siguen realizándose tras concatenar; no se promete un pipeline completo de memoria constante. Al activar bloques conviene verificar la inferencia de columnas heterogéneas de la fuente.

`date_formats` por columna canónica permite fechas explícitas, con inferencia al omitirlo. Weather acepta `date_format`. Ejemplo de dataset:

```yaml
date_columns: [event_date]
date_formats:
  event_date: "%d/%m/%Y %H:%M:%S"
csv_chunksize: 100000
```

**Pruebas:** worker real con stdout global intacto, cancelación de trabajo en cola, rechazo de escritores concurrentes, recuperación de interrupción, fecha explícita, rutas weather, CSV por bloques, exportación interrumpida, los contratos de las tres ciudades y construcción de features en ambos perfiles, además de integración pequeña core/monthly. No se midió el rendimiento con fuentes de varios GB ni se validó un proveedor QGIS.

**Historia:** no requiere modificar datos originales; usar registry para procedencia y reconstrucción controlada.

## Validación y alcance

- Bloque 0–4: 43 pruebas correctas antes de continuar.
- Bloque 5–6: 47 pruebas correctas antes de continuar.
- Suite final: **59 pruebas correctas**, 7,840 segundos.
- Comando: `python -m unittest discover -s tests -q` con `PYTHONPATH=src`.
- Entorno utilizado: `C:/Users/Fernando/miniforge3/envs/urban-risk-kit/python.exe`.
- Empaquetado: `pip wheel . --no-deps --no-build-isolation`; instalación de comprobación en un directorio temporal, sin cambiar el entorno del usuario. Se comprobaron imports, esquemas, plantillas y render del dashboard desde el wheel instalado fuera del checkout.

No se descargaron ni modificaron datasets originales ni se ejecutaron reconstrucciones de resultados reales. Las ejecuciones de integración se hicieron en directorios temporales. Se conservaron los archivos locales no versionados de Seattle y `content.txt`. Los notebooks y grandes experimentos históricos no se volvieron a ejecutar.


## Seguimiento: límites horarios y verificación de timestamps

Se corrigió el defecto confirmado de límites a medianoche: las ventanas de calendario ahora incluyen el día completo del corte histórico y del final objetivo, mediante intervalos semiabiertos. Los registros a las 00:00 y 01:00 pertenecen al periodo que comienza, sin desplazar horas originales. Se ajustaron las referencias de features, auxiliary y weather al mismo límite de información y se añadieron finales exclusivos explícitos a las tablas/reportes.

Se añadió `date_boundaries.py`, la auditoría `timestamp_audit` de preparación, visualización en el dashboard y la opción por dataset `drop_exact_duplicates: true` (desactivada por defecto). Se detectan timestamps compartidos sin confundirlos con incidentes duplicados. La eliminación opcional solo afecta filas completamente idénticas después del mapeo, antes de normalizar fechas; IDs/horas diferentes se conservan.

Pruebas añadidas en `tests/test_calendar_boundaries.py`: particiones anuales consecutivas, horas 00/01, último nanosegundo, febrero bisiesto, corte intradiario, día local con DST, recencia sin valores negativos, auditoría de timestamps simultáneos y deduplicación explícita. Suite: **66 pruebas correctas** en 8,076 segundos.

Verificación de solo lectura sobre el intermediate de Seattle: ventana anual corregida 2024 = 3.678, calendario = 3.678; ventana anual corregida 2025 = 3.465, calendario = 3.465. No se regeneraron ni sobrescribieron los resultados reales. Repetir las tablas/evaluaciones afectadas para actualizar las métricas. Este seguimiento no cambia el detector estacional ni la distinción pendiente entre métricas Top-K agregadas y por corte.


## Seguimiento: pendientes estacionales y Top-K mensual completados

Se sustituyó la comparación estadística global por referencias del mismo mes calendario en hasta siete años anteriores, con al menos tres referencias y exclusión de meses extremos potencialmente parciales. Se conserva la detección de ceros y caídas fuertes, se maneja MAD=0 con un piso de dispersión para conteos, y se explicita el fallback cuando falta historia estacional. Se registran referencias, mediana, escala y método; no se eliminan registros. La función `temporal_coverage` mantiene su interfaz, por lo que preparación, baseline y monthly utilizan la misma lógica.

Los resúmenes mensuales de clasificación/regresión/ablación utilizan `global_top_*`, `monthly_mean_top_*`, `monthly_weighted_top_*` y metadata de agregación. La revisión del contrato de desarrollo descrita al final eliminó las columnas ambiguas `top_*`. Los reportes `_by_cutoff.csv` permiten comparar todos los modelos con la misma selección por mes que los benchmarks; incluyen fechas, horizontes y presupuestos Top-K. Las ablaciones añaden experimento/columnas y ordenan su resumen de consola por lift mensual. Los nuevos outputs forman parte de los manifiestos y del descubrimiento incluso con rutas personalizadas. El dashboard explica ambas métricas y la referencia estacional.

Archivos: `temporal.py`, `modeling.py`, `experimental/model_experiments.py`, `experimental/pipeline_runs.py`, `experimental/ablation.py`, `pipeline_config.py`, `manifests.py`, `status.py`, `dashboard/templates/city.html`; pruebas en `tests/test_seasonal_and_monthly_metrics.py` y extensión de `tests/test_audit.py`.

Verificación de solo lectura sobre los archivos existentes de Seattle: julio de 2023/2024/2025 se compara con siete julios previos y ya no recibe la alerta estadística global (medianas 311/346/364). En el holdout existente, Top 10% global = 65,0466%, promedio mensual = 65,9825%, ponderado mensual = 65,2005%; son agregaciones distintas, no resultados de un reentrenamiento nuevo.

Pruebas: picos estacionales recurrentes, invierno con baja frecuencia normal, pico excepcional con MAD cero, meses vacíos/incompletos, historia corta, agregaciones deliberadamente diferentes, meses sin objetivos, varias predicciones, presupuestos/fechas por corte y exportación/descubrimiento con rutas personalizadas; integración de ablaciones con ambos grupos de features. Reejecutar los workflows afectados para obtener los nuevos JSON/CSV: no se sobrescribieron resultados reales durante la verificación y no se requiere modificar YAML.

Validación final de este seguimiento: **82 pruebas correctas**, 9,799 segundos; `git diff --check` sin errores.


## Contrato mensual limpio y validación desde cero

Se adoptó el criterio de desarrollo sin consumidores externos: el CSV mensual no exporta columnas ambiguas `top_*`, metadatos `legacy_*` ni aliases redundantes `primary_top_*`. La métrica principal se llama directamente `monthly_mean_top_*` y mantiene `primary_top_k_scope=monthly_equal_weight_mean`. Las alternativas son `monthly_weighted_top_*` y `global_top_*`; el alcance de estas últimas se declara en `global_top_k_scope`. Las columnas principales se presentan primero en clasificación, regresión y ablación. El dashboard, la documentación y las pruebas usan el contrato explícito. La fórmula de cada agregación y las predicciones no se modificaron.

Las funciones genéricas de evaluación de un solo corte conservan sus métricas locales `top_*`: no existe allí la ambigüedad de mezclar varios cortes. El evaluador mensual convierte sus cálculos intermedios a nombres globales explícitos antes de construir la tabla de salida. No hay lógica de migración ni necesidad de compatibilidad con CSV antiguos.

Prueba añadida: `tests/test_monthly_fresh_start.py`. Ejecuta desde outputs inexistentes los pasos download, intermediate, grid, baseline, supervised, monthly y monthly_evaluation con estimadores nativos; añade ablation al perfil con assets. Se ejercitan los tres slugs de ciudad con fixtures sintéticos y ambos perfiles, en directorios temporales. Verifica esquemas CSV, orden de columnas, igualdad del promedio mensual con el detalle por corte, manifiestos vigentes y render del dashboard. Esto no sustituye la evaluación de calidad con las fuentes reales de CDMX/SF ni representa un nuevo experimento real de esas ciudades.

Validación final: **84 pruebas correctas**, 39,323 segundos; `git diff --check` sin errores. La ejecución nativa se realizó con las DLL de `urban-risk-kit` en PATH y límites de hilos para fixtures pequeños. El entorno emitió una advertencia de threadpoolctl por cargar Intel/LLVM OpenMP; los entrenamientos y comprobaciones terminaron correctamente. No se instalaron bibliotecas ni se modificó el entorno persistente del usuario.

Los datasets y resultados reales existentes se conservaron. Para adoptar el nuevo contrato en esos resultados hay que regenerar las evaluaciones afectadas; no se cambian archivos históricos durante una consulta de estado.


## Corrección de duplicados con atributos GeoJSON estructurados

El intermediate real de SF fallaba al aplicar `DataFrame.duplicated()` a las columnas `media_url` y `point_geom`, que contienen listas/diccionarios. Se añadió `duplicates.py`: las estructuras anidadas se convierten en claves inmutables únicamente en una tabla temporal de comparación. El orden de las claves de un diccionario no altera su identidad; el orden de una lista sí. Los valores originales, tipos, geometría y CRS no se modifican.

Se usa la misma comparación en el conteo de duplicados, deduplicación configurada por columnas/filas, revisión de identificadores, equivalencias `24:00`/`00:00` y auditoría de timestamps. No se omiten las columnas problemáticas ni se utiliza su representación de texto para decidir igualdad. Se mantienen los registros con atributos anidados contradictorios.

Pruebas añadidas en `tests/test_nested_duplicates.py`: diccionarios anidados y orden de claves, listas ordenadas, arrays/sets, strings literales, geometría/CRS, limpieza por subset, normalización completa, equivalencias horarias y conflictos. Suite completa: **90 pruebas correctas** en 46,113 segundos.

Comprobación con el archivo real completo `sewer_311_events.geojson`, en un directorio temporal: 141.583 filas originales; 0 duplicados exactos detectados; 0 fechas/geometrías inválidas; 11.632 filas fuera de los bounds ya configurados; 129.951 finales. Preparación completa y exportación/relectura GeoPackage verificadas con 129.951 filas y CRS consistente. No se modificaron fuentes ni resultados reales, ni se cambiaron filtros, YAML o reglas espaciales. Reintentar Build intermediate data aplica la corrección.
