"""Etiquetas por idioma y ayuda identificada por pantalla y versión."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import ConfigDict, StringConstraints, field_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar
from app.modules.parametros import diseno_comprobante
from app.modules.parametros.campos_adicionales import entidad_sesion

router = APIRouter(prefix="/personalizacion", dependencies=[Depends(solo_parametros())])
Db = Annotated[Connection, Depends(cooperativa)]
Admin = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Clave = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_.-]{0,99}$")]
Idioma = Annotated[str, Path(pattern=r"^[a-z]{2,3}(?:-[A-Z]{2})?$", max_length=16)]
Version = Annotated[str, Path(pattern=r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,47}$")]
ManualClave = Annotated[str, StringConstraints(pattern=r"^[0-9A-Za-z_-]{1,100}$")]


def _validar_texto(valor: str, maximo: int) -> str:
    # Azure usa nvarchar: los caracteres suplementarios cuentan por dos.
    if len(valor.encode("utf-16-le")) // 2 > maximo:
        raise ValueError("El texto supera la longitud permitida.")
    if any((ord(c) < 32 and c not in "\n\t") or 127 <= ord(c) < 160 for c in valor):
        raise ValueError("El texto contiene caracteres de control.")
    return valor


class TextoEtiqueta(CamelModel):
    model_config = ConfigDict(extra="forbid")
    texto: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]

    @field_validator("texto")
    @classmethod
    def texto_valido(cls, valor: str) -> str:
        return _validar_texto(valor, 200)


class TextoAyuda(CamelModel):
    model_config = ConfigDict(extra="forbid")
    texto: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    manual_clave: ManualClave | None = None

    @field_validator("texto")
    @classmethod
    def texto_valido(cls, valor: str) -> str:
        return _validar_texto(valor, 2000)


class EtiquetaVista(TextoEtiqueta):
    clave: str
    idioma: str


class AyudaVista(TextoAyuda):
    pantalla: str
    idioma: str
    version_app: str


_LISTAR_ETIQUETAS = text("""
    SELECT Clave AS clave, Idioma AS idioma, Texto AS texto
    FROM Parametros.Etiqueta
    WHERE IdEntidad=:entidad AND Idioma IN (:idioma,:general)
    ORDER BY Clave, CASE WHEN Idioma=:idioma THEN 0 ELSE 1 END
""")
_LEER_AYUDA = text("""
    SELECT TOP (1) Pantalla AS pantalla, Idioma AS idioma, VersionApp AS version_app,
                   Texto AS texto, ManualClave AS manual_clave
    FROM Parametros.Ayuda
    WHERE IdEntidad=:entidad AND Pantalla=:pantalla AND VersionApp=:version
      AND Idioma IN (:idioma,:general)
    ORDER BY CASE WHEN Idioma=:idioma THEN 0 ELSE 1 END
""")
_GUARDAR_ETIQUETA = text("""
    UPDATE Parametros.Etiqueta WITH (UPDLOCK,SERIALIZABLE) SET Texto=:texto
    WHERE IdEntidad=:entidad AND Clave=:clave AND Idioma=:idioma;
    IF @@ROWCOUNT=0
        INSERT Parametros.Etiqueta (IdEntidad,Clave,Idioma,Texto)
        VALUES (:entidad,:clave,:idioma,:texto);
""")
_GUARDAR_AYUDA = text("""
    UPDATE Parametros.Ayuda WITH (UPDLOCK,SERIALIZABLE)
    SET Texto=:texto, ManualClave=:manual_clave
    WHERE IdEntidad=:entidad AND Pantalla=:pantalla AND VersionApp=:version AND Idioma=:idioma;
    IF @@ROWCOUNT=0
        INSERT Parametros.Ayuda (IdEntidad,Pantalla,Idioma,VersionApp,Texto,ManualClave)
        VALUES (:entidad,:pantalla,:idioma,:version,:texto,:manual_clave);
""")
_TABLAS = {
    "etiquetas": text("SELECT OBJECT_ID(N'Parametros.Etiqueta',N'U')"),
    "ayuda": text("SELECT OBJECT_ID(N'Parametros.Ayuda',N'U')"),
}

_ROTULO_CLIENTE = text("""
    SELECT TOP (1) Texto FROM Parametros.Etiqueta
    WHERE IdEntidad=:entidad AND Clave='cliente' AND Idioma IN ('es-EC','es')
    ORDER BY CASE WHEN Idioma='es-EC' THEN 0 ELSE 1 END
""")


def rotulo_cliente_para_comprobante(conn: Connection) -> str | None:
    """La plantilla de ventanilla está en español ecuatoriano."""
    if conn.execute(_TABLAS["etiquetas"]).scalar() is None:
        return None
    return conn.execute(
        _ROTULO_CLIENTE, {"entidad": entidad_sesion()}
    ).scalar_one_or_none()


def _asegurar_instalacion(
    conn: Connection, tabla: Literal["etiquetas", "ayuda"]
) -> None:
    if conn.execute(_TABLAS[tabla]).scalar() is None:
        raise problema(
            503,
            "PERSONALIZACION_NO_DISPONIBLE",
            "La personalización no está habilitada.",
        )


@router.get("/etiquetas/{idioma}")
def consultar_etiquetas(
    idioma: Idioma, conn: Db, response: Response
) -> list[EtiquetaVista]:
    entidad = entidad_sesion()
    _asegurar_instalacion(conn, "etiquetas")
    filas = conn.execute(
        _LISTAR_ETIQUETAS,
        {"entidad": entidad, "idioma": idioma, "general": idioma.split("-")[0]},
    ).mappings()
    preferencias: dict[str, EtiquetaVista] = {}
    for fila in filas:
        etiqueta = EtiquetaVista.model_validate(fila)
        preferencias.setdefault(etiqueta.clave, etiqueta)
    response.headers["Cache-Control"] = "no-store"
    return list(preferencias.values())


@router.get("/ayuda/{pantalla}/{version}/{idioma}")
def consultar_ayuda(
    pantalla: Clave, version: Version, idioma: Idioma, conn: Db, response: Response
) -> AyudaVista:
    entidad = entidad_sesion()
    _asegurar_instalacion(conn, "ayuda")
    fila = (
        conn.execute(
            _LEER_AYUDA,
            {
                "entidad": entidad,
                "pantalla": pantalla,
                "version": version,
                "idioma": idioma,
                "general": idioma.split("-")[0],
            },
        )
        .mappings()
        .first()
    )
    if fila is None:
        raise problema(
            404, "AYUDA_NO_CONFIGURADA", "No hay ayuda para la pantalla y versión."
        )
    response.headers["Cache-Control"] = "no-store"
    return AyudaVista.model_validate(fila)


@router.put("/etiquetas/{clave}/{idioma}", openapi_extra={"x-roles": ["ADMIN"]})
def guardar_etiqueta(
    clave: Clave,
    idioma: Idioma,
    datos: TextoEtiqueta,
    usuario: Admin,
    conn: Db,
    request: Request,
    response: Response,
) -> EtiquetaVista:
    entidad = entidad_sesion()
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.Etiqueta",
            usuario,
            ip_cliente(request.scope),
            "Configuración de etiqueta",
            f"{clave}|{idioma}",
        ) as evento,
        conn.begin(),
    ):
        _asegurar_instalacion(conn, "etiquetas")
        conn.execute(
            _GUARDAR_ETIQUETA,
            {
                "entidad": entidad,
                "clave": clave,
                "idioma": idioma,
                "texto": datos.texto,
            },
        )
        evento.confirmar(conn, cambios={"clave": clave, "idioma": idioma})
    response.headers["Cache-Control"] = "no-store"
    return EtiquetaVista(clave=clave, idioma=idioma, texto=datos.texto)


@router.put(
    "/ayuda/{pantalla}/{version}/{idioma}", openapi_extra={"x-roles": ["ADMIN"]}
)
def guardar_ayuda(
    pantalla: Clave,
    version: Version,
    idioma: Idioma,
    datos: TextoAyuda,
    usuario: Admin,
    conn: Db,
    request: Request,
    response: Response,
) -> AyudaVista:
    entidad = entidad_sesion()
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.Ayuda",
            usuario,
            ip_cliente(request.scope),
            "Configuración de ayuda y manual",
            f"{pantalla}|{version}|{idioma}",
        ) as evento,
        conn.begin(),
    ):
        _asegurar_instalacion(conn, "ayuda")
        conn.execute(
            _GUARDAR_AYUDA,
            {
                "entidad": entidad,
                "pantalla": pantalla,
                "version": version,
                "idioma": idioma,
                **datos.model_dump(),
            },
        )
        evento.confirmar(
            conn, cambios={"pantalla": pantalla, "version": version, "idioma": idioma}
        )
    response.headers["Cache-Control"] = "no-store"
    return AyudaVista(
        pantalla=pantalla, version_app=version, idioma=idioma, **datos.model_dump()
    )


@router.get("/comprobantes/ventanilla", openapi_extra={"x-roles": ["ADMIN"]})
def consultar_diseno_comprobante(
    usuario: Admin, conn: Db, response: Response
) -> diseno_comprobante.DisenoComprobante:
    response.headers["Cache-Control"] = "no-store"
    return diseno_comprobante.leer(conn) or diseno_comprobante.DisenoComprobante(
        titulo=diseno_comprobante.DEFAULT_TITULO
    )


@router.put("/comprobantes/ventanilla", openapi_extra={"x-roles": ["ADMIN"]})
def guardar_diseno_comprobante(
    datos: diseno_comprobante.DisenoComprobante,
    usuario: Admin,
    conn: Db,
    request: Request,
    response: Response,
) -> diseno_comprobante.DisenoComprobante:
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.DisenoComprobante",
            usuario,
            ip_cliente(request.scope),
            "Diseño del comprobante de ventanilla",
            "VENTANILLA",
        ) as evento,
        conn.begin(),
    ):
        diseno_comprobante.guardar(conn, datos)
        evento.confirmar(conn, cambios={"formato": datos.formato})
    response.headers["Cache-Control"] = "no-store"
    return datos
