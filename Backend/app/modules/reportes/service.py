"""Lógica de negocio del motor de reportes (E8-03)."""

import csv
import json
import re
import time
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from typing import Any

from fastapi import HTTPException, Response
from sqlalchemy import Connection

from app.core import pdf as pdf_tool
from app.core.api.errors import problema
from app.core.config.logs import trace_id_actual
from app.core.csv import autorizar, celda_csv, enmascarar_documento
from app.core.security import audit, exportaciones
from app.core.security.auth import Usuario
from app.core.security.operador import exigir_id_interno
from app.modules.auth.agencias import es_matriz_activa
from app.modules.parametros import general
from app.modules.reportes import definicion as registro
from app.modules.reportes import repository as repo
from app.modules.reportes.definicion import Columna, Definicion, Filtro
from app.modules.reportes.schemas import (
    ColumnaCatalogo,
    EjecucionItem,
    FiltroCatalogo,
    PageEjecuciones,
    ReporteCatalogo,
    VistaReporte,
)

_ECUADOR = timezone(timedelta(hours=-5))
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_RECHAZOS_REGISTRABLES = frozenset(
    {"RANGO_EXCEDIDO", "EXPORTACION_MUY_GRANDE", "FORMATO_NO_PERMITIDO"}
)
_ROLES_TODAS_EJECUCIONES = frozenset({"ADMIN", "AUDITOR"})


def enmascarar_tarjeta(valor: Any) -> str:
    """PCI DSS 3.4.1: muestra solo los primeros 6 y últimos 4 caracteres."""
    texto = "" if valor is None else str(valor).strip()
    if len(texto) <= 10:
        return "*" * len(texto)
    return texto[:6] + "*" * (len(texto) - 10) + texto[-4:]


def enmascarar_valor(valor: Any, columna: Columna, permisos: Collection[str]) -> Any:
    """Enmascarado único para vista previa, CSV y PDF."""
    if valor is None or columna.sensible is None:
        return valor
    if columna.sensible == "tarjeta":
        return enmascarar_tarjeta(valor)
    if columna.sensible == "documento":
        if columna.permiso_completo and columna.permiso_completo in permisos:
            return valor
        return enmascarar_documento(str(valor))
    return valor


def enmascarar_filtros(defn: Definicion, filtros: Mapping[str, Any]) -> dict[str, Any]:
    """Solo filtros declarados, con identificadores enmascarados."""
    resultado: dict[str, Any] = {}
    for filtro in defn.filtros:
        valor = filtros.get(filtro.nombre)
        if valor is None:
            continue
        if filtro.identificador:
            resultado[filtro.nombre] = enmascarar_documento(str(valor))
        elif isinstance(valor, date):
            resultado[filtro.nombre] = valor.isoformat()
        else:
            resultado[filtro.nombre] = valor
    return resultado


def _puede(fila: Mapping[str, Any], usuario: Usuario) -> bool:
    """El rol decide quién consulta cada reporte (regla de core/security/permisos.py)."""
    permitidos = {r.strip() for r in str(fila["Roles"]).split(",")}
    return bool(permitidos & set(usuario.roles))


def listar_reportes(coop: Connection, usuario: Usuario) -> list[ReporteCatalogo]:
    """Lista los reportes activos con definición en código y permiso del usuario."""
    filas = repo.listar_definiciones_activas(coop)
    resultado: list[ReporteCatalogo] = []
    for fila in filas:
        defn = registro.obtener(fila["Codigo"])
        if defn is None or not _puede(fila, usuario):
            continue
        resultado.append(
            ReporteCatalogo(
                codigo=fila["Codigo"],
                nombre=fila["Nombre"],
                modulo=fila["Modulo"],
                filtros=[
                    FiltroCatalogo(
                        nombre=f.nombre,
                        etiqueta=f.etiqueta,
                        tipo=f.tipo,
                        obligatorio=f.obligatorio,
                        opciones=list(f.opciones),
                    )
                    for f in defn.filtros
                ],
                columnas=[
                    ColumnaCatalogo(
                        clave=c.clave,
                        titulo=c.titulo,
                        tipo=c.tipo,
                        total=c.total,
                    )
                    for c in defn.columnas
                ],
                formatos=[
                    fmt.strip()
                    for fmt in str(fila["Formatos"]).split(",")
                    if fmt.strip()
                    and (
                        defn.permiso_exportacion is None
                        or defn.permiso_exportacion in usuario.permisos
                    )
                ],
                rango_maximo_dias=int(fila["RangoMaximoDias"]),
            )
        )
    return resultado


def _resolver_reporte(
    coop: Connection, codigo: str, usuario: Usuario
) -> tuple[Definicion, dict[str, Any]]:
    defn = registro.obtener(codigo)
    fila = repo.obtener_definicion(coop, codigo)
    if defn is None or fila is None or fila["Estado"] != "A":
        raise problema(
            404, "REPORTE_NO_EXISTE", "El reporte no existe o no está disponible."
        )
    if not _puede(fila, usuario):
        raise problema(
            403, "SIN_PERMISO", "No tiene permiso para acceder a este reporte."
        )
    return defn, fila


def _convertir_filtro(filtro: Filtro, valor: Any) -> Any:
    if valor is None:
        return None
    if filtro.tipo == "fecha":
        if isinstance(valor, datetime):
            raise ValueError("fecha")
        if isinstance(valor, date):
            return valor
        if isinstance(valor, str):
            return date.fromisoformat(valor)
        raise ValueError("fecha")
    if filtro.tipo == "entero":
        if isinstance(valor, bool) or not isinstance(valor, int):
            raise ValueError("entero")
        return valor
    if filtro.tipo == "texto":
        if not isinstance(valor, str) or len(valor) > 100 or _CONTROL_RE.search(valor):
            raise ValueError("texto")
        return valor
    if filtro.tipo == "opcion":
        if not isinstance(valor, str) or valor not in filtro.opciones:
            raise ValueError("opcion")
        return valor
    raise ValueError("tipo")


def _validar_filtros(defn: Definicion, crudos: Mapping[str, Any]) -> dict[str, Any]:
    declarados = {f.nombre: f for f in defn.filtros}
    desconocidos = set(crudos) - set(declarados)
    if desconocidos:
        raise problema(
            400,
            "DATOS_INVALIDOS",
            f"Filtros no declarados: {', '.join(sorted(desconocidos))}.",
        )
    validados: dict[str, Any] = {}
    for filtro in defn.filtros:
        valor = crudos.get(filtro.nombre)
        if filtro.obligatorio and (valor is None or valor == ""):
            raise problema(
                400,
                "DATOS_INVALIDOS",
                f"El filtro {filtro.etiqueta} es obligatorio.",
            )
        try:
            validados[filtro.nombre] = _convertir_filtro(filtro, valor)
        except ValueError:
            raise problema(
                400,
                "DATOS_INVALIDOS",
                f"Valor inválido para el filtro {filtro.etiqueta}.",
            ) from None
    return validados


def _validar_rango(
    defn: Definicion, filtros: Mapping[str, Any], rango_max_dias: int
) -> None:
    if not defn.filtro_desde or not defn.filtro_hasta:
        return
    desde = filtros.get(defn.filtro_desde)
    hasta = filtros.get(defn.filtro_hasta)
    if isinstance(desde, date) and isinstance(hasta, date):
        if hasta < desde:
            raise problema(
                422,
                "RANGO_EXCEDIDO",
                f"La fecha hasta no puede ser anterior a desde (límite {rango_max_dias} días).",
            )
        if (hasta - desde).days + 1 > rango_max_dias:
            raise problema(
                422,
                "RANGO_EXCEDIDO",
                f"El rango de fechas no puede superar {rango_max_dias} días.",
            )


def _alcance_agencias(defn: Definicion, usuario: Usuario) -> tuple[str, ...] | None:
    if defn.columna_agencia is None:
        return None
    agencia_activa = usuario.agencia()
    if agencia_activa is not None and es_matriz_activa(agencia_activa):
        return None
    permitidas = usuario.agencias_permitidas()
    if not permitidas:
        raise problema(
            403,
            "AGENCIA_REQUERIDA",
            "Su usuario no tiene agencias asignadas para este reporte.",
        )
    return permitidas


def _registrar_evento(
    *,
    codigo: str,
    usuario: Usuario,
    ip: str,
    filtros_mascarados: dict[str, Any],
    filas: int,
    formato: str,
    duracion_ms: int,
    resultado: str,
) -> None:
    filtros_json = json.dumps(filtros_mascarados, ensure_ascii=False, default=str)
    repo.registrar_ejecucion(
        codigo=codigo,
        usuario_id=exigir_id_interno(usuario.interno()),
        id_agencia=usuario.agencia(),
        filtros_json=filtros_json,
        filas=filas,
        formato=formato,
        duracion_ms=duracion_ms,
        resultado=resultado,
        id_correlacion=trace_id_actual.get(),
    )
    accion = "REP_EJECUCION" if formato == "Vista" else "REP_EXPORTACION"
    audit.registrar(
        audit.EventoAuditoria(
            accion=accion,
            tabla="Reportes.Ejecucion",
            id_registro=codigo,
            resultado="Exitoso" if resultado == "Exitoso" else "Fallido",
            usuario=usuario.interno(),
            ip=ip,
            descripcion=f"reporte={codigo} formato={formato} filas={filas}",
            roles=usuario.roles_texto(),
            agencia=usuario.agencia(),
            sesion=usuario.id_sesion,
            cambios={
                "codigo": codigo,
                "filtros": filtros_mascarados,
                "filas": filas,
                "formato": formato,
            },
        )
    )


def _codigo_http(exc: HTTPException) -> str | None:
    if isinstance(exc.detail, dict):
        codigo = exc.detail.get("code")
        return str(codigo) if codigo is not None else None
    return None


def _enmascarar_fila(
    defn: Definicion, fila: Mapping[str, Any], permisos: Collection[str]
) -> dict[str, Any]:
    return {
        col.clave: enmascarar_valor(fila.get(col.clave), col, permisos)
        for col in defn.columnas
    }


def ejecutar_vista(
    coop: Connection,
    codigo: str,
    filtros_crudos: dict[str, Any],
    page: int,
    page_size: int,
    usuario: Usuario,
    ip: str,
) -> VistaReporte:
    inicio = time.monotonic()
    defn, fila_def = _resolver_reporte(coop, codigo, usuario)
    filtros = _validar_filtros(defn, filtros_crudos)
    agencias = _alcance_agencias(defn, usuario)
    mascarados = enmascarar_filtros(defn, filtros)

    try:
        _validar_rango(defn, filtros, int(fila_def["RangoMaximoDias"]))
        with repo.conexion_reportes(defn.base) as conn_rep:
            filas, total, totales = repo.ejecutar_vista(
                conn_rep, defn, filtros, agencias, page, page_size, usuario=usuario
            )
    except HTTPException as exc:
        if _codigo_http(exc) in _RECHAZOS_REGISTRABLES:
            _registrar_evento(
                codigo=codigo,
                usuario=usuario,
                ip=ip,
                filtros_mascarados=mascarados,
                filas=0,
                formato="Vista",
                duracion_ms=int((time.monotonic() - inicio) * 1000),
                resultado="Rechazado",
            )
        raise
    except Exception:
        _registrar_evento(
            codigo=codigo,
            usuario=usuario,
            ip=ip,
            filtros_mascarados=mascarados,
            filas=0,
            formato="Vista",
            duracion_ms=int((time.monotonic() - inicio) * 1000),
            resultado="Fallido",
        )
        raise

    items = [_enmascarar_fila(defn, f, usuario.permisos) for f in filas]
    _registrar_evento(
        codigo=codigo,
        usuario=usuario,
        ip=ip,
        filtros_mascarados=mascarados,
        filas=len(items),
        formato="Vista",
        duracion_ms=int((time.monotonic() - inicio) * 1000),
        resultado="Exitoso",
    )
    return VistaReporte(
        items=items,
        totales=totales,
        total=total,
        page=page,
        page_size=page_size,
    )


def _nombre_archivo(codigo: str) -> str:
    return f"{codigo}_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"


def _construir_csv(
    defn: Definicion, filas: list[dict[str, Any]], permisos: Collection[str]
) -> bytes:
    salida = StringIO(newline="")
    salida.write("\ufeff")
    escritor = csv.writer(salida)
    escritor.writerow([col.titulo for col in defn.columnas])
    for fila in filas:
        enmascarada = _enmascarar_fila(defn, fila, permisos)
        escritor.writerow(celda_csv(enmascarada[col.clave]) for col in defn.columnas)
    return salida.getvalue().encode("utf-8")


def _totales_filas(
    defn: Definicion, filas: list[dict[str, Any]]
) -> list[tuple[str, Decimal]]:
    totales: list[tuple[str, Decimal]] = []
    for col in defn.columnas:
        if not col.total:
            continue
        suma = sum(
            (Decimal(str(f[col.clave])) for f in filas if f.get(col.clave) is not None),
            Decimal(0),
        )
        totales.append((col.titulo, suma))
    return totales


def _construir_pdf(
    coop: Connection,
    defn: Definicion,
    nombre_reporte: str,
    mascarados: dict[str, Any],
    filas: list[dict[str, Any]],
    usuario: Usuario,
    marca: str = "",
) -> bytes:
    doc = pdf_tool.DocumentoPdf(
        nombre_reporte,
        institucion=pdf_tool.institucion_actual(coop),
        generado_por=usuario.nombre,
    )
    doc.titulo(nombre_reporte)
    if marca:
        doc.subtitulo("SEG-" + marca)
    etiquetas = {f.nombre: f.etiqueta for f in defn.filtros}
    if mascarados:
        doc.campos([(etiquetas.get(k, k), str(v)) for k, v in mascarados.items()])
    filas_pdf = [
        [
            enmascarar_valor(f.get(col.clave), col, usuario.permisos)
            for col in defn.columnas
        ]
        for f in filas
    ]
    doc.tabla([col.titulo for col in defn.columnas], filas_pdf)
    totales = _totales_filas(defn, filas)
    if totales:
        doc.subtitulo("Totales")
        doc.campos([(titulo, str(valor)) for titulo, valor in totales])
    return doc.contenido()


def exportar_reporte(
    coop: Connection,
    codigo: str,
    formato: str,
    filtros_crudos: dict[str, Any],
    usuario: Usuario,
    ip: str,
) -> Response:
    inicio = time.monotonic()
    defn, fila_def = _resolver_reporte(coop, codigo, usuario)
    autorizar(usuario)  # exportar exige además org-exportar, como los demás listados
    if defn.permiso_exportacion and defn.permiso_exportacion not in usuario.permisos:
        raise problema(
            403, "SIN_PERMISO", "No tiene permiso para exportar este reporte."
        )
    filtros = _validar_filtros(defn, filtros_crudos)
    agencias = _alcance_agencias(defn, usuario)
    mascarados = enmascarar_filtros(defn, filtros)
    formato_reg = formato if formato in {"CSV", "PDF"} else "CSV"

    try:
        formatos_habilitados = {
            f.strip() for f in str(fila_def["Formatos"]).split(",") if f.strip()
        }
        if formato not in formatos_habilitados:
            raise problema(
                422,
                "FORMATO_NO_PERMITIDO",
                f"El formato {formato} no está permitido para este reporte.",
            )
        _validar_rango(defn, filtros, int(fila_def["RangoMaximoDias"]))
        clave_param = "REP_FILAS_MAX_CSV" if formato == "CSV" else "REP_FILAS_MAX_PDF"
        tope_param = int(
            str(general.valor(coop, clave_param, datetime.now(_ECUADOR).date()))
        )
        max_efectivo = min(int(fila_def["FilasMaximas"]), tope_param)
        with repo.conexion_reportes(defn.base) as conn_rep:
            filas = repo.ejecutar_exportacion(
                conn_rep, defn, filtros, agencias, max_efectivo, usuario=usuario
            )
        if len(filas) > max_efectivo:
            raise problema(
                422,
                "EXPORTACION_MUY_GRANDE",
                f"El reporte supera el límite de {max_efectivo} filas para {formato}.",
            )
        marca = exportaciones.controlar(
            usuario, ip, codigo, formato, len(filas), [filtros, filas]
        )
        if isinstance(marca, Response):
            return marca
        nombre = _nombre_archivo(codigo)
        if formato == "CSV":
            contenido = _construir_csv(defn, filas, usuario.permisos)
            if marca:
                contenido += f"SEG-{marca}\r\n".encode()
        else:
            contenido = _construir_pdf(
                coop, defn, fila_def["Nombre"], mascarados, filas, usuario, marca
            )
    except HTTPException as exc:
        if _codigo_http(exc) in _RECHAZOS_REGISTRABLES:
            _registrar_evento(
                codigo=codigo,
                usuario=usuario,
                ip=ip,
                filtros_mascarados=mascarados,
                filas=0,
                formato=formato_reg,
                duracion_ms=int((time.monotonic() - inicio) * 1000),
                resultado="Rechazado",
            )
        raise
    except Exception:
        _registrar_evento(
            codigo=codigo,
            usuario=usuario,
            ip=ip,
            filtros_mascarados=mascarados,
            filas=0,
            formato=formato_reg,
            duracion_ms=int((time.monotonic() - inicio) * 1000),
            resultado="Fallido",
        )
        raise

    _registrar_evento(
        codigo=codigo,
        usuario=usuario,
        ip=ip,
        filtros_mascarados=mascarados,
        filas=len(filas),
        formato=formato,
        duracion_ms=int((time.monotonic() - inicio) * 1000),
        resultado="Exitoso",
    )
    if formato == "CSV":
        return Response(
            content=contenido,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{nombre}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    return pdf_tool.respuesta_pdf(contenido, nombre)


def listar_ejecuciones(
    coop: Connection,
    usuario: Usuario,
    *,
    desde: date | None,
    hasta: date | None,
    codigo: str | None,
    page: int,
    page_size: int,
) -> PageEjecuciones:
    if desde is not None and hasta is not None and hasta < desde:
        raise problema(
            422,
            "RANGO_INVALIDO",
            "La fecha hasta no puede ser anterior a desde.",
        )
    usuario_id = (
        None
        if _ROLES_TODAS_EJECUCIONES & set(usuario.roles)
        else exigir_id_interno(usuario.interno())
    )
    filas, total = repo.listar_ejecuciones(
        coop,
        usuario_id=usuario_id,
        desde=desde,
        hasta=hasta,
        codigo=codigo,
        page=page,
        page_size=page_size,
    )
    items = [
        EjecucionItem(
            id_ejecucion=f["IdEjecucion"],
            codigo=f["Codigo"],
            usuario_id=f["UsuarioID"],
            id_agencia=f["IdAgencia"],
            fecha_utc=f["FechaUTC"],
            filtros=f["Filtros"],
            filas=f["Filas"],
            formato=f["Formato"],
            duracion_ms=f["DuracionMs"],
            resultado=f["Resultado"],
            id_correlacion=f["IdCorrelacion"],
        )
        for f in filas
    ]
    return PageEjecuciones(items=items, total=total, page=page, page_size=page_size)
