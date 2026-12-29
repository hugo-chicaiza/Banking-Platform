"""CAJ-I06.1. Una atención por consulta, con reloj UTC de SQL Server."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from typing import Literal
from uuid import UUID, uuid4

from PIL import Image, ImageDraw
from pydantic import Field, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money
from app.core.csv import enmascarar_documento
from app.core.database import entidad
from app.core.security import mfa
from app.core.security.auth import Usuario
from app.core.security.cuentas import enmascarar_cuenta
from app.core.security.operador import (
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
)
from app.modules.caja.schemas import Entrada
from app.modules.clientes import repository as clientes
from app.modules.clientes.schemas import DesafioRevelacion
from app.modules.clientes.visibilidad import puede_consultar_ficha
from app.modules.cuentas.service import alertas_operativas
from app.modules.seguridad import funciones


class BuscarSocio(Entrada):
    cedula: str | None = Field(default=None, repr=False, pattern=r"^[0-9]{10}$")
    numero_cuenta: str | None = Field(
        default=None, repr=False, pattern=r"^[0-9A-Za-z-]{1,20}$"
    )

    @model_validator(mode="after")
    def una_clave(self):
        if (self.cedula is None) == (self.numero_cuenta is None):
            raise ValueError("Indique solo cédula o número de cuenta.")
        return self


class CuentaFicha(CamelModel):
    numero_cuenta: str
    tipo_cuenta: str
    estado: str
    saldo: Money
    saldo_retenido: Money
    saldo_disponible: Money
    alertas: list[str]


class Atencion(Entrada):
    id_atencion: UUID


class FichaSocio(Atencion):
    nombre: str
    identificacion: str
    cuentas: list[CuentaFicha]
    alertas: list[str]
    foto_png: str = Field(
        description="PNG en base64. Ejemplo sintético sin valor de identificación."
    )
    firma_png: str = Field(
        description="PNG en base64. Ejemplo sintético sin valor de autorización."
    )


class DuracionAtencion(Atencion):
    duracion_ms: int


class CampoFicha(Atencion):
    campo: Literal["identificacion", "numeroCuenta"]
    indice: int | None = Field(
        None,
        ge=0,
        strict=True,
        description="Posición desde cero en cuentas, solo para numeroCuenta.",
    )

    @model_validator(mode="after")
    def indice_cuenta(self):
        if (self.campo == "numeroCuenta") != (self.indice is not None):
            raise ValueError("El índice se requiere solo para una cuenta.")
        return self


class RevelarFicha(CampoFicha):
    id_desafio: str = Field(pattern=r"^[A-Za-z0-9_]{1,100}$")
    comprobante: str = Field(max_length=200, repr=False)
    codigo: str = Field(pattern=r"^[0-9]{6}$", repr=False)


class ValorFicha(CamelModel):
    valor: str


def _ejemplo(firma: bool, variante: int) -> str:
    imagen = Image.new("RGB", (160, 96), "white")
    dibujo = ImageDraw.Draw(imagen)
    color = ("#173c68", "#006956", "#61336a")[variante % 3]
    if firma:
        dibujo.line(
            [
                (12, 62),
                (49, 13),
                (30, 67),
                (74, 29),
                (63, 55),
                (97, 34),
                (89, 47),
                (146, 39),
            ],
            fill=color,
            width=3,
        )
    else:
        dibujo.ellipse((60, 6, 100, 46), fill=color)
        dibujo.rounded_rectangle((42, 49, 118, 77), radius=13, fill=color)
    dibujo.text((55, 80), "MUESTRA", fill=color)
    salida = BytesIO()
    imagen.save(salida, "PNG")
    return b64encode(salida.getvalue()).decode("ascii")


def _contexto(
    conn: Connection, usuario: Usuario, operador: int, *, revelar: bool = False
) -> dict:
    actual = entidad.actual()
    if (
        not actual
        or "CAJERO" not in usuario.roles
        or not actual.activa
        or not usuario.id_sesion
        or not puede_consultar_ficha(usuario, revelar=revelar)
    ):
        raise problema(403, "FICHA_NO_AUTORIZADA", "Sin acceso a la ficha.")
    parametros = {
        "entidad": actual.id,
        "usuario": operador,
        "agencia": exigir_agencia_autorizada(usuario, exigir_agencia(usuario)),
    }
    jornada = conn.scalar(
        text("""
        SELECT TOP (1) IdJornadaCaja FROM Caja.JornadasCaja WITH (HOLDLOCK)
        WHERE IdEntidad=:entidad AND IdEntidad=CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))
          AND IdUsuario=:usuario AND IdAgencia=:agencia AND Estado='ABIERTA'
        ORDER BY IdJornadaCaja DESC
    """),
        parametros,
    )
    if jornada is None:
        raise problema(
            409,
            "SIN_JORNADA_ABIERTA",
            "Se requiere jornada abierta en la agencia activa.",
        )
    return {
        "entidad": actual.id,
        "jornada": jornada,
        "agencia": parametros["agencia"],
        "sesion": sha256(usuario.id_sesion.encode()).digest(),
    }


def _socio(conn: Connection, datos: BuscarSocio, contexto: dict) -> dict:
    filas = (
        conn.execute(
            text("""
        SELECT TOP (2) cl.IdCliente, cl.Identificacion, cl.Estado,
            COALESCE(NULLIF(TRIM(cl.RazonSocial), ''), TRIM(CONCAT_WS(' ',cl.Nombres,cl.Apellidos))) AS Nombre
        FROM Clientes.Cliente cl WITH (HOLDLOCK)
        WHERE cl.IdEntidad=:entidad AND cl.Estado NOT IN ('Eliminado','Cerrado')
          AND ((cl.TipoDocumento='C' AND cl.Identificacion=:cedula
                AND (cl.IdAgenciaRegistro=:agencia OR EXISTS (
                    SELECT 1 FROM Cuentas.Cuenta cta
                    WHERE cta.IdEntidad=cl.IdEntidad AND cta.IdCliente=cl.IdCliente
                      AND cta.IdAgencia=:agencia AND cta.Estado NOT IN ('Cerrada','Anulada'))))
            OR EXISTS (
            SELECT 1 FROM Cuentas.Cuenta c WHERE c.IdEntidad=cl.IdEntidad
            AND c.IdCliente=cl.IdCliente AND c.IdAgencia=:agencia AND c.NumeroCuenta=:numero
            AND c.Estado NOT IN ('Cerrada','Anulada')))
    """),
            {**contexto, "cedula": datos.cedula, "numero": datos.numero_cuenta},
        )
        .mappings()
        .all()
    )
    if len(filas) != 1:
        raise problema(
            404, "SOCIO_NO_ENCONTRADO", "No se encontró un socio inequívoco."
        )
    return dict(filas[0])


def _cuentas(conn: Connection, socio: int, agencia: str) -> list[dict]:
    return [
        c
        for c in clientes.listar_cuentas_perfil(conn, socio, agencia=agencia)
        if c["estado"] not in {"Cerrada", "Anulada"}
    ]


def _resumen(c: dict, estado: str) -> CuentaFicha:
    alertas = alertas_operativas(
        {
            "EstadoCuenta": c["estado"],
            "EstadoCliente": estado,
            "CodigoTipoProducto": c["codigo_tipo"],
            "PermiteOperacionesPresenciales": c["presencial"],
        },
        "D",
        "VENT",
    )
    if c["saldo_retenido"] > 0:
        alertas.append("SALDO_RETENIDO")
    return CuentaFicha(
        numero_cuenta=enmascarar_cuenta(c["numero_cuenta"]),
        tipo_cuenta=c["tipo_cuenta"],
        estado=c["estado"],
        saldo=c["saldo"],
        saldo_retenido=c["saldo_retenido"],
        saldo_disponible=c["saldo_disponible"],
        alertas=alertas,
    )


TABLA = "Clientes.Cliente"


def consultar(
    conn: Connection, usuario: Usuario, operador: int, ip: str, datos: BuscarSocio
) -> FichaSocio:
    with auditar("CAJ_FICHA", TABLA, usuario, ip, "consulta") as registro, conn.begin():
        contexto = _contexto(conn, usuario, operador)
        socio = _socio(conn, datos, contexto)
        cliente = socio["IdCliente"]
        registro.id_registro = str(cliente)
        atencion = uuid4()
        conn.execute(
            text("""
            INSERT Caja.AtencionSocio(IdEntidad,IdAtencion,IdJornadaCaja,IdCliente,Sesion)
            VALUES (:entidad,:id,:jornada,:socio,:sesion)
        """),
            {**contexto, "id": str(atencion), "socio": cliente},
        )
        ficha = FichaSocio(
            id_atencion=atencion,
            nombre=socio["Nombre"],
            identificacion=enmascarar_documento(socio["Identificacion"]),
            alertas=[] if socio["Estado"] == "Activo" else ["CLIENTE_NO_ACTIVO"],
            cuentas=[
                _resumen(c, socio["Estado"])
                for c in _cuentas(conn, cliente, contexto["agencia"])
            ],
            foto_png=_ejemplo(False, cliente),
            firma_png=_ejemplo(True, cliente),
        )
        registro.confirmar(conn)
        for accion in ("CAJ_FOTO", "CAJ_FIRMA"):
            with auditar(accion, TABLA, usuario, ip, "muestra", str(cliente)) as evento:
                evento.confirmar(conn)
        return ficha


def finalizar(
    conn: Connection, usuario: Usuario, operador: int, ip: str, datos: Atencion
) -> DuracionAtencion:
    with (
        auditar("CAJ_FIN_ATENCION", TABLA, usuario, ip, "fin") as registro,
        conn.begin(),
    ):
        params = {**_contexto(conn, usuario, operador), "id": str(datos.id_atencion)}
        conn.execute(
            text("""
            UPDATE Caja.AtencionSocio SET FinUtc=SYSUTCDATETIME()
            WHERE IdEntidad=:entidad AND IdAtencion=:id AND IdJornadaCaja=:jornada
              AND Sesion=:sesion AND FinUtc IS NULL
        """),
            params,
        )
        fila = (
            conn.execute(
                text("""
            SELECT IdCliente, DuracionMs FROM Caja.AtencionSocio
            WHERE IdEntidad=:entidad AND IdAtencion=:id AND IdJornadaCaja=:jornada AND Sesion=:sesion
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise problema(404, "ATENCION_NO_ENCONTRADA", "Atención no disponible.")
        registro.id_registro = str(fila["IdCliente"])
        registro.confirmar(conn)
        return DuracionAtencion(
            id_atencion=datos.id_atencion, duracion_ms=fila["DuracionMs"]
        )


def identificador(
    conn: Connection, usuario: Usuario, operador: int, ip: str, datos: CampoFicha
) -> DesafioRevelacion | ValorFicha:
    accion = "CAJ_REVELAR" if isinstance(datos, RevelarFicha) else "CAJ_DESAFIO"
    with auditar(accion, TABLA, usuario, ip, datos.campo) as registro, conn.begin():
        params = {
            **_contexto(conn, usuario, operador, revelar=True),
            "id": str(datos.id_atencion),
        }
        fila = (
            conn.execute(
                text("""
            SELECT cl.IdCliente, cl.Identificacion FROM Caja.AtencionSocio a WITH (HOLDLOCK)
            JOIN Clientes.Cliente cl ON cl.IdEntidad=a.IdEntidad AND cl.IdCliente=a.IdCliente
            WHERE a.IdEntidad=:entidad AND a.IdAtencion=:id AND a.IdJornadaCaja=:jornada
              AND a.Sesion=:sesion AND a.FinUtc IS NULL AND cl.Estado NOT IN ('Eliminado','Cerrado')
              AND (cl.IdAgenciaRegistro=:agencia OR EXISTS (
                  SELECT 1 FROM Cuentas.Cuenta cta
                  WHERE cta.IdEntidad=cl.IdEntidad AND cta.IdCliente=cl.IdCliente
                    AND cta.IdAgencia=:agencia AND cta.Estado NOT IN ('Cerrada','Anulada')))
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise problema(404, "ATENCION_NO_ENCONTRADA", "Atención no disponible.")
        registro.id_registro = str(fila["IdCliente"])
        recurso = f"{params['entidad']}:{datos.id_atencion}:{registro.id_registro}:{datos.campo}"
        valor = fila["Identificacion"]
        if datos.indice is not None:
            if (
                "cuentas-ver-numero" not in usuario.permisos
                or "cuentas.verNumero" not in funciones.efectivos(usuario).funciones
            ):
                raise problema(403, "SIN_PERMISO", "No puede revelar este número.")
            cuentas = _cuentas(conn, fila["IdCliente"], params["agencia"])
            if datos.indice >= len(cuentas):
                raise problema(404, "CUENTA_NO_ENCONTRADA", "Cuenta no disponible.")
            cuenta = cuentas[datos.indice]
            recurso += f":{cuenta['id_cuenta']}"
            valor = cuenta["numero_cuenta"]
        if isinstance(datos, RevelarFicha):
            if not mfa.verificar(
                usuario,
                "caja.revelar",
                recurso,
                datos.id_desafio,
                datos.comprobante,
                datos.codigo,
            ):
                raise problema(422, "MFA_INVALIDO", "Código inválido o vencido.")
            registro.confirmar(conn)
            return ValorFicha(valor=valor)
        reto = mfa.pedir_desafio(usuario, "caja.revelar", recurso)
        registro.confirmar(conn)
        return DesafioRevelacion(
            id_desafio=reto.id_desafio,
            comprobante=reto.comprobante,
            expira_en=reto.expira_en,
        )
