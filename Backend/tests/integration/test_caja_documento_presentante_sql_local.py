"""Regresión QA Azure (traceId 3f18a42a): DOCUMENTO_NO_COINCIDE con el documento correcto.

Clientes guarda la letra histórica en Cliente.TipoDocumento ('C', 'R', 'P') y los documentos
en Clientes.ClienteDocumento con el código del catálogo ('CED', 'RUC', 'PAS'), que es lo que
envía la ventanilla. Caja comparaba 'C' con 'CED'. Se prueba sobre tablas reales en una
copia desechable, sin jornada: la causa está en la verificación de identidad.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import cast
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.modules.caja import persona_ventanilla
from tests.copias_sql import copia_desechable, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E7_DOCUMENTO_SQL") != "1",
    reason="Requiere SQL Server local con CooperativaDB_E7_Actual_Lab",
)


@pytest.fixture(scope="module")
def conn() -> Iterator[Connection]:
    with contextmanager(copia_desechable)(
        "CooperativaDB_E7_Actual_Lab", "CooperativaDB_DOC_Lab"
    ) as base:
        engine = motor(base)
        with engine.connect() as c:
            c.execute(
                text("""
                MERGE Catalogo.TipoDocumentoIdentidad AS t
                USING (VALUES ('CED',N'Cédula','EC_CEDULA','DIGITOS',10,10,1,0,0,0),
                              ('RUC',N'RUC','EC_RUC','DIGITOS',13,13,1,1,0,0),
                              ('PAS',N'Pasaporte','NINGUNO','ALFANUMERICO',5,20,1,0,1,1))
                      AS v(Codigo,Nombre,Algoritmo,Patron,Minima,Maxima,Natural,Juridico,Pais,Vence)
                ON t.Codigo = v.Codigo
                WHEN NOT MATCHED THEN INSERT
                    (Codigo,Nombre,Algoritmo,PatronCaracteres,LongitudMinima,LongitudMaxima,
                     AplicaNatural,AplicaJuridico,RequierePais,RequiereVencimiento,
                     PermitePrincipal,AccionAlVencer)
                VALUES (v.Codigo,v.Nombre,v.Algoritmo,v.Patron,v.Minima,v.Maxima,v.Natural,
                        v.Juridico,v.Pais,v.Vence,1,'Avisar');
                """)
            )
            c.commit()
            yield c
        engine.dispose()


def _cliente(c: Connection, letra: str, identificacion: str) -> int:
    return int(
        c.scalar(
            text("""
            INSERT Clientes.Cliente
                (Identificacion,TipoDocumento,TipoCliente,Nombres,Apellidos,Genero,EstadoCivil,
                 FechaNacimiento,TelefonoCelular,ConsentimientoDatos,FechaConsentimiento,
                 CreadoPor,Estado)
            OUTPUT inserted.IdCliente
            VALUES (:doc,:letra,'Natural','Ficticio','Documento E7','F','Soltero','19900101',
                    '0000000000',1,SYSUTCDATETIME(),7,'Activo')
            """),
            {"doc": identificacion, "letra": letra},
        )
    )


def _documento(
    c: Connection,
    cliente: int,
    tipo: str,
    numero: str,
    principal: bool,
    estado: str,
    *,
    vence: str | None = "20991231",
    emisor: str | None = "ECU",
) -> None:
    """Pasaporte con país y vencimiento por defecto (los exige su tipo); CED sin ellos."""
    pas = tipo == "PAS"
    c.execute(
        text("""
        INSERT Clientes.ClienteDocumento (IdCliente,TipoDocumento,Numero,Principal,Estado,
                                          CodigoPaisEmision,FechaVencimiento)
        VALUES (:cliente,:tipo,:numero,:principal,:estado,:emisor,:vence)
        """),
        {
            "cliente": cliente,
            "tipo": tipo,
            "numero": numero,
            "principal": principal,
            "estado": estado,
            "emisor": emisor if pas else None,
            "vence": vence if pas else None,
        },
    )


def _numero(prefijo: str) -> str:
    return f"{prefijo}{uuid4().int % 10**9:09d}"


def _codigo(c: Connection, *args: object) -> str:
    with pytest.raises(HTTPException) as error:
        persona_ventanilla.presentante_retiro(c, *args)  # type: ignore[arg-type]
    return cast(dict[str, str], error.value.detail)["code"]


def test_cedula_registrada_por_clientes_coincide(conn: Connection) -> None:
    """El caso de Azure: letra 'C' en la ficha y 'CED' en ClienteDocumento."""
    cedula = _numero("9")
    titular = _cliente(conn, "C", cedula)
    _documento(conn, titular, "CED", cedula, True, "REGISTRADO")
    persona = persona_ventanilla.presentante_retiro(
        conn, titular, titular, "CED", f" {cedula} "
    )
    assert (persona.rol, persona.tipo_documento, persona.numero_documento) == (
        "Titular",
        "CED",
        None,
    )
    assert _codigo(conn, titular, titular, "RUC", cedula) == "DOCUMENTO_NO_COINCIDE"
    assert _codigo(conn, titular, titular, "CED", _numero("8")) == (
        "DOCUMENTO_NO_COINCIDE"
    )


def test_autorizado_con_su_pasaporte_y_no_con_el_documento_del_titular(
    conn: Connection,
) -> None:
    cedula, pasaporte = _numero("9"), f"AB{uuid4().hex[:7].upper()}"
    titular = _cliente(conn, "C", cedula)
    _documento(conn, titular, "CED", cedula, True, "REGISTRADO")
    autorizado = _cliente(conn, "P", pasaporte)
    _documento(conn, autorizado, "PAS", pasaporte, True, "REGISTRADO")
    persona = persona_ventanilla.presentante_retiro(
        conn, titular, autorizado, "PAS", pasaporte.lower()
    )
    assert (persona.rol, persona.tipo_documento) == ("Autorizado", "PAS")
    assert _codigo(conn, titular, autorizado, "CED", cedula) == "DOCUMENTO_NO_COINCIDE"


def test_ficha_anterior_sin_documentos_se_traduce_como_en_clientes(
    conn: Connection,
) -> None:
    cedula = _numero("7")
    cliente = _cliente(conn, "C", cedula)
    persona = persona_ventanilla.presentante_retiro(
        conn, cliente, cliente, "CED", cedula
    )
    assert persona.tipo_documento == "CED"


@pytest.mark.parametrize("estado", ["ANULADO", "POR_CORREGIR"])
def test_documento_que_no_identifica_se_rechaza(conn: Connection, estado: str) -> None:
    """Como en Clientes: ni la ficha ni un documento en revisión identifican a la persona."""
    cedula = _numero("6")
    cliente = _cliente(conn, "C", cedula)
    _documento(conn, cliente, "CED", cedula, True, estado)
    assert _codigo(conn, cliente, cliente, "CED", cedula) == "DOCUMENTO_NO_COINCIDE"


def test_otro_documento_registrado_y_vigente_de_la_persona(conn: Connection) -> None:
    """Decisión 15/12: vale cualquier documento REGISTRADO y vigente, no solo el principal."""
    cedula, pasaporte = _numero("9"), f"CD{uuid4().hex[:7].upper()}"
    cliente = _cliente(conn, "C", cedula)
    _documento(conn, cliente, "CED", cedula, True, "REGISTRADO")
    _documento(conn, cliente, "PAS", pasaporte, False, "REGISTRADO")
    persona = persona_ventanilla.presentante_retiro(
        conn, cliente, cliente, "PAS", pasaporte
    )
    assert persona.tipo_documento == "PAS"


@pytest.mark.parametrize(
    ("vence", "emisor"),
    [("20200101", "ECU"), (None, "ECU"), ("20991231", None)],
    ids=["vencido", "sin-vencimiento", "sin-pais"],
)
def test_documento_de_la_persona_no_vigente(
    conn: Connection, vence: str | None, emisor: str | None
) -> None:
    """Como Clientes: VENCIDO y POR_COMPLETAR no identifican; la cédula sí."""
    cedula, pasaporte = _numero("9"), f"EF{uuid4().hex[:7].upper()}"
    cliente = _cliente(conn, "C", cedula)
    _documento(conn, cliente, "CED", cedula, True, "REGISTRADO")
    _documento(
        conn, cliente, "PAS", pasaporte, False, "REGISTRADO", vence=vence, emisor=emisor
    )
    assert _codigo(conn, cliente, cliente, "PAS", pasaporte) == "DOCUMENTO_NO_VIGENTE"
    assert persona_ventanilla.presentante_retiro(conn, cliente, cliente, "CED", cedula)


def test_documento_de_otra_persona_no_coincide(conn: Connection) -> None:
    propia, ajena = _numero("9"), _numero("9")
    cliente = _cliente(conn, "C", propia)
    _documento(conn, cliente, "CED", propia, True, "REGISTRADO")
    otro = _cliente(conn, "C", ajena)
    _documento(conn, otro, "CED", ajena, True, "REGISTRADO")
    assert _codigo(conn, cliente, cliente, "CED", ajena) == "DOCUMENTO_NO_COINCIDE"
