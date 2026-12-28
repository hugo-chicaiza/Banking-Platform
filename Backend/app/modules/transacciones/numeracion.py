from datetime import date, datetime
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.database.entidad import ENTIDAD_SQL, declarar_recurso
from app.modules.transacciones.dependencias import Numeracion

CODIGOS_CONSULTA = {"Ahorro": "311000", "Corriente": "312000"}


def bloquear_numeracion(conn: Connection) -> bool:
    # Recurso global compartible por futuros proveedores de numeración. El bloqueo
    # pertenece a la transacción, se libera con commit/rollback, nunca con el proceso.
    resultado = conn.execute(
        text(f"""
        IF @@TRANCOUNT = 0 BEGIN TRANSACTION;
        {declarar_recurso("'Transacciones.Numeracion'")}
        DECLARE @resultado int;
        EXEC @resultado = sys.sp_getapplock
            @Resource = @recurso, @LockMode = 'Exclusive',
            @LockOwner = 'Transaction', @LockTimeout = 5000;
        SELECT @resultado;
    """)
    ).scalar_one()
    return type(resultado) is int and resultado >= 0


def siguiente_secuencial(conn: Connection, fecha: date) -> int | None:
    # Sin asumir que el histórico respeta nuestra convención. Un valor ajeno
    # cancela la numeración; nunca se ignora para reiniciar silenciosamente.
    fila = (
        conn.execute(
            text(f"""
        SELECT COALESCE(MAX(TRY_CONVERT(int, Secuencial)), 0) AS Maximo,
               COALESCE(SUM(CAST(CASE
                   WHEN Secuencial IS NULL OR LEN(Secuencial) <> 6
                     OR Secuencial COLLATE Latin1_General_100_BIN2 LIKE '%[^0-9]%'
                   THEN 1 ELSE 0 END AS bigint)), 0) AS Invalidos
        FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
        WHERE FechaSistema = :fecha AND IdEntidad = {ENTIDAD_SQL}
    """),  # nosec B608 - solo constantes del codigo
            {"fecha": fecha},
        )
        .mappings()
        .one()
    )
    return None if fila["Invalidos"] else int(fila["Maximo"]) + 1


def reservar_secuencial_diario(conn: Connection, fecha: date, siguiente: int) -> int:
    """Reserva el mayor siguiente sin perder registros de otros productores."""
    reservado = conn.execute(
        text(f"""
            SET NOCOUNT ON;
            DECLARE @entidad smallint = {ENTIDAD_SQL};
            DECLARE @fecha date = :fecha, @siguiente int = :siguiente;
            DECLARE @ultimo int = (
                SELECT UltimoNumero
                FROM Transacciones.SecuenciaDiaria WITH (UPDLOCK, HOLDLOCK)
                WHERE IdEntidad = @entidad AND FechaSistema = @fecha
            );
            IF @ultimo IS NULL
                INSERT Transacciones.SecuenciaDiaria (IdEntidad, FechaSistema, UltimoNumero)
                OUTPUT inserted.UltimoNumero
                VALUES (@entidad, @fecha, @siguiente);
            ELSE IF @ultimo < 999999
                UPDATE Transacciones.SecuenciaDiaria
                SET UltimoNumero = CASE WHEN UltimoNumero >= @siguiente
                                        THEN UltimoNumero + 1 ELSE @siguiente END
                OUTPUT inserted.UltimoNumero
                WHERE IdEntidad = @entidad AND FechaSistema = @fecha;
            ELSE
                SELECT CAST(NULL AS int) WHERE 1 = 0;
        """),  # nosec B608 - solo constantes del codigo
        {"fecha": fecha, "siguiente": siguiente},
    ).scalar_one_or_none()
    if reservado is None:
        raise problema(503, "NUMERACION_AGOTADA", "La numeración no está disponible.")
    return int(reservado)


def identificadores_ocupados(conn: Connection, datos: dict[str, Any]) -> bool:
    return (
        conn.execute(
            text(f"""
        SELECT CASE WHEN EXISTS (
            SELECT 1 FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
            WHERE NumeroComprobante = CONVERT(varchar(30), :comprobante)
              AND IdEntidad = {ENTIDAD_SQL}
        ) OR EXISTS (
            SELECT 1 FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
            WHERE RRN = CONVERT(char(12), :rrn) AND RRN IS NOT NULL
              AND IdEntidad = {ENTIDAD_SQL}
        ) OR EXISTS (
            SELECT 1 FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
            WHERE FechaSistema = :fecha AND IdEntidad = {ENTIDAD_SQL} AND (
                STAN = CONVERT(char(6), :stan) OR Secuencial = CONVERT(char(6), :secuencial)
            )
        ) THEN 1 END
    """),  # nosec B608 - solo constantes del codigo
            datos,
        ).scalar_one_or_none()
        is not None
    )


def numerar_consulta(conn: Connection, ahora: datetime, tipo_cuenta: str) -> Numeracion:
    """Secuencia diaria no cíclica; STAN/DE11 de seis dígitos y RRN/DE37 de doce.

    Convención interna, no algoritmo impuesto por ISO. FechaSistema procede del
    reloj SQL del llamador; no usar la fecha contable ni un contador en memoria.
    El applock se conserva hasta el commit. No habilita otras operaciones.
    """
    if tipo_cuenta not in CODIGOS_CONSULTA:
        raise problema(
            409, "TIPO_CUENTA_NO_PERMITIDO", "La cuenta no permite consultas ATM."
        )
    return numerar_transaccion(conn, ahora, "ATM", CODIGOS_CONSULTA[tipo_cuenta])


def numerar_transaccion(
    conn: Connection,
    ahora: datetime,
    prefijo: str,
    procesamiento: str,
    comprobante_reservado: str | None = None,
) -> Numeracion:
    """Emite identificadores después de adquirir el bloqueo de numeración."""
    siguiente = siguiente_secuencial(conn, ahora.date())
    if siguiente is None:
        raise problema(
            503, "NUMERACION_NO_DISPONIBLE", "El histórico requiere revisión."
        )
    if not 1 <= siguiente <= 999999:
        raise problema(503, "NUMERACION_AGOTADA", "La numeración no está disponible.")
    if comprobante_reservado is not None:
        siguiente = reservar_secuencial_diario(conn, ahora.date(), siguiente)
    secuencial = f"{siguiente:06d}"
    rrn = ahora.strftime("%y%m%d") + secuencial
    comprobante = comprobante_reservado or (
        prefijo + "-" + ahora.strftime("%Y%m%d") + "-" + secuencial
    )
    if identificadores_ocupados(
        conn,
        {
            "comprobante": comprobante,
            "rrn": rrn,
            "stan": secuencial,
            "secuencial": secuencial,
            "fecha": ahora.date(),
        },
    ):
        raise problema(
            503, "NUMERACION_NO_DISPONIBLE", "El histórico requiere revisión."
        )
    return Numeracion(
        comprobante,
        secuencial,
        procesamiento,
        secuencial,
        rrn,
        None,
    )


def prefijo_valido(prefijo: str) -> bool:
    return (
        len(prefijo) == 3
        and prefijo.isascii()
        and prefijo.isalpha()
        and prefijo.isupper()
    )


def reservar_comprobante_ventanilla(
    conn: Connection, agencia: str, canal: int, prefijo_canal: str = "VEN"
) -> str:
    """Reserva el siguiente comprobante dentro de la transacción monetaria."""
    if len(agencia) != 3 or not agencia.isascii() or not agencia.isalnum():
        raise problema(503, "NUMERACION_NO_DISPONIBLE", "Código de agencia inválido.")
    if not prefijo_valido(prefijo_canal):
        raise problema(
            503, "CONFIGURACION_INCOMPLETA", "Prefijo de comprobante inválido."
        )
    prefijo = f"{prefijo_canal}-{agencia}-"
    numero = conn.execute(
        text(f"""
        SET NOCOUNT ON;
        DECLARE @entidad smallint = {ENTIDAD_SQL};
        IF NOT EXISTS (
            SELECT 1 FROM Transacciones.SecuenciaComprobante WITH (UPDLOCK, HOLDLOCK)
            WHERE IdEntidad = @entidad AND IdAgencia = :agencia AND IdCanal = :canal
        )
        BEGIN
            INSERT INTO Transacciones.SecuenciaComprobante
                (IdEntidad, IdAgencia, IdCanal, UltimoNumero)
            SELECT @entidad, :agencia, :canal, COALESCE(MAX(TRY_CONVERT(bigint, RIGHT(NumeroComprobante, 7))), 0)
            FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
            WHERE IdEntidad = @entidad AND NumeroComprobante LIKE CONVERT(varchar(30), :patron) AND LEN(NumeroComprobante) = 15
              AND RIGHT(NumeroComprobante, 7) COLLATE Latin1_General_100_BIN2 NOT LIKE '%[^0-9]%';
        END;
        UPDATE Transacciones.SecuenciaComprobante
        SET UltimoNumero = UltimoNumero + 1
        OUTPUT inserted.UltimoNumero
        WHERE IdEntidad = @entidad AND IdAgencia = :agencia AND IdCanal = :canal
          AND UltimoNumero < 9999999;
        """),  # nosec B608 - solo constantes del codigo
        {"agencia": agencia, "canal": canal, "patron": prefijo + "%"},
    ).scalar_one_or_none()
    if numero is None:
        raise problema(503, "NUMERACION_AGOTADA", "La numeración no está disponible.")
    return f"{prefijo}{numero:07d}"
