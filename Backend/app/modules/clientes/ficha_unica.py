"""CLI-I02.2 · Una sola ficha por persona.

Quien ya consta como garante externo conserva su registro al hacerse cliente: aquí se
enlaza con la ficha. Y antes del alta se avisa de las fichas que podrían ser la misma
persona. Solo avisa: el documento repetido es lo único que impide registrar.
"""

from sqlalchemy import Connection, text

from app.core.csv import enmascarar_documento
from app.modules.clientes import repository
from app.modules.clientes.parecidos import clave_sonido, numero_nacional
from app.modules.clientes.schemas import (
    FichaParecida,
    MotivoParecido,
    Parecidos,
    ParecidosBody,
)

# Partículas de los apellidos, como suenan: solas no identifican a nadie.
_PARTICULAS = frozenset({"DE", "DEL", "LA", "LAS", "LOS", "I"})
_MAXIMO = 10
_MOTIVOS: tuple[MotivoParecido, ...] = ("NACIMIENTO", "TELEFONO", "CORREO")


def enlazar_garantes(
    conn: Connection,
    id_cliente: int,
    *,
    actor: int,
    ip: str,
    id_solicitud: int | None = None,
) -> None:
    """Enlaza la ficha con los garantes externos que son esa persona por su documento.

    Se llama en la transacción que agrega el documento, con `bloquear_identidad` tomado.
    Con ficha deja de ser externo (`CK_Garante_Origen`), pero conserva su registro, sus
    créditos y la fecha de su consentimiento: cambia el vínculo, no para qué se tratan
    sus datos. No se enlaza si las fechas de nacimiento se contradicen; el pasaporte
    exige que ambas consten, porque el garante no guarda el país que lo emitió."""
    garantes = conn.execute(
        text("""
            SET NOCOUNT ON;
            DECLARE @enlazados TABLE (IdGarante int);
            UPDATE g SET IdCliente = c.IdCliente, EsExterno = 0
            OUTPUT inserted.IdGarante INTO @enlazados
            FROM Clientes.Cliente c
            JOIN Clientes.ClienteDocumento d
                ON d.IdCliente = c.IdCliente AND d.Estado <> 'ANULADO'
            JOIN Credito.Garante g ON g.EsExterno = 1 AND g.IdCliente IS NULL
                AND (
                    -- Cédula y RUC «cédula + 001» son la misma persona. Los garantes
                    -- antiguos no guardan el tipo de documento.
                    d.TipoDocumento IN ('CED', 'RUC')
                    AND COALESCE(g.CodigoTipoDocumento, d.TipoDocumento) IN ('CED', 'RUC')
                    AND (UPPER(TRIM(g.Identificacion)) = d.Numero
                        OR d.TipoDocumento = 'RUC'
                            AND UPPER(TRIM(g.Identificacion)) + '001' = d.Numero
                        OR d.TipoDocumento = 'CED'
                            AND UPPER(TRIM(g.Identificacion)) = d.Numero + '001')
                    AND (g.FechaNacimiento IS NULL OR c.FechaNacimiento IS NULL
                        OR g.FechaNacimiento = c.FechaNacimiento)
                    OR d.TipoDocumento = 'PAS' AND g.CodigoTipoDocumento = 'PAS'
                    AND UPPER(TRIM(g.Identificacion)) = d.Numero
                    AND g.FechaNacimiento = c.FechaNacimiento
                )
            WHERE c.IdCliente = :cliente AND c.TipoCliente = 'Natural'
              AND c.Estado <> 'Eliminado';
            SELECT IdGarante FROM @enlazados ORDER BY IdGarante;
        """),
        {"cliente": id_cliente},
    ).scalars()
    for id_garante in garantes.all():
        repository.insertar_historial_cliente(
            conn,
            id_cliente=id_cliente,
            tipo_operacion="U",
            campo="Garante",
            modificado_por=actor,
            direccion_ip=ip,
            observaciones="Ya constaba como garante externo con este documento.",
            valor_nuevo=str(id_garante),
            id_solicitud=id_solicitud,
        )


def buscar_parecidos(conn: Connection, datos: ParecidosBody) -> Parecidos:
    """Personas con un nombre que suena parecido y el mismo nacimiento, celular o correo.

    El celular o el correo solos no avisan: una familia los comparte."""
    filas = conn.execute(
        text("""
            SELECT TOP (500) c.IdCliente AS id_cliente, c.Nombres AS nombres,
                c.Apellidos AS apellidos, c.Identificacion AS identificacion,
                c.Estado AS estado, c.IdAgenciaRegistro AS id_agencia_registro,
                igual.nacimiento, igual.telefono, igual.correo
            FROM Clientes.Cliente c
            CROSS APPLY (
                SELECT CASE WHEN c.FechaNacimiento = :nacimiento THEN 1 ELSE 0 END AS nacimiento,
                    -- El celular se compara como en la búsqueda (CLI-I02.4)
                    CASE WHEN REPLACE(TRANSLATE(c.TelefonoCelular, '+-(). ', '      '), ' ', '')
                        LIKE :telefono THEN 1 ELSE 0 END AS telefono,
                    CASE WHEN c.Email = :correo THEN 1 ELSE 0 END AS correo
            ) igual
            WHERE c.TipoCliente = 'Natural' AND c.Estado <> 'Eliminado'
              AND igual.nacimiento + igual.telefono + igual.correo > 0
            ORDER BY igual.nacimiento + igual.telefono + igual.correo DESC, c.IdCliente
        """),
        {
            "nacimiento": datos.fecha_nacimiento,
            "telefono": None
            if datos.telefono_celular is None
            else "%" + numero_nacional(datos.telefono_celular),
            "correo": datos.email,
        },
    ).mappings()
    nombres, apellidos = _palabras(datos.nombres), _palabras(datos.apellidos)
    fichas = [
        FichaParecida(
            id_cliente=fila["id_cliente"],
            nombre=f"{fila['nombres']} {fila['apellidos']}",
            identificacion=enmascarar_documento(fila["identificacion"]),
            estado=fila["estado"],
            id_agencia_registro=fila["id_agencia_registro"],
            coincidencias=[m for m in _MOTIVOS if fila[m.lower()]],
        )
        for fila in filas
        if _mismo_nombre(
            nombres, apellidos, _palabras(f"{fila['nombres']} {fila['apellidos']}")
        )
    ]
    return Parecidos(fichas=fichas[:_MAXIMO])


def _palabras(nombre: str) -> list[str]:
    clave = clave_sonido(nombre) or ""
    return [palabra for palabra in clave.split() if palabra not in _PARTICULAS]


def _mismo_nombre(nombres: list[str], apellidos: list[str], ficha: list[str]) -> bool:
    """Coinciden un nombre y un apellido, en cualquier orden: la ficha pudo guardarlos al
    revés o con uno solo de los dos."""
    return any(
        nombre in ficha
        and apellido in ficha
        and (nombre != apellido or ficha.count(nombre) > 1)
        for nombre in nombres
        for apellido in apellidos
    )
