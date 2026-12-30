"""NOT-I02 · Plantillas, preferencias y altas o bajas en SQL Server real.

Usa la base desechable de test_notificaciones_sql.py, con todas las migraciones aplicadas.
"""

from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from app.core.database import entidad
from app.modules.aprobaciones.registro import Objetivo
from app.modules.clientes import archivos_huerfanos
from app.modules.notificaciones import (
    plantillas_repository,
    plantillas_service,
    preferencias,
    service,
)
from app.modules.notificaciones.modelos import Aviso, Canal
from tests.integration.test_notificaciones_sql import (  # noqa: F401
    _PLANTILLAS,
    _migrar,
    _servicio,
    motor,
    pytestmark,
)

UNA, OTRA = entidad.Entidad(1), entidad.Entidad(2)
AUTOR, APROBADOR = 7, 8
CUOTA = "{{nombre}}, su cuota de {{monto}} vence pronto. {{baja}}"


def _crear(
    motor,  # noqa: F811
    evento: str,
    *,
    cuerpo: str = CUOTA,
    canal: Canal = "SMS",
    en: entidad.Entidad = UNA,
    **vigencia: date | None,
) -> int:
    contenido = {
        "Asunto": "Aviso",
        "Cuerpo": cuerpo,
        "VigenciaDesde": vigencia.get("desde"),
        "VigenciaHasta": vigencia.get("hasta"),
    }
    with entidad.en_entidad(en), motor.begin() as conn:
        return plantillas_service.crear(
            conn,
            evento=evento,
            canal=canal,
            segmento="TODOS",
            contenido=contenido,
            por=AUTOR,
            hoy=date(2020, 1, 1),
        )[1]


def _aprobar(motor, id_version: int, en: entidad.Entidad = UNA) -> None:  # noqa: F811
    objetivo = Objetivo("PlantillaAviso", str(id_version), None)
    with entidad.en_entidad(en), motor.begin() as conn:
        plantillas_service.OPERACION.manejador.preparar(
            conn, objetivo, {}, date(2020, 1, 1)
        )
    with entidad.en_entidad(en), motor.begin() as conn:
        plantillas_service.aprobar(conn, objetivo, APROBADOR)


def _version(motor, id_version: int, en: entidad.Entidad = UNA) -> dict[str, Any]:  # noqa: F811
    with entidad.en_entidad(en), motor.connect() as conn:
        return plantillas_service.version_de(conn, id_version)


def _enviar(motor, monto: int = 20, **cambios: Any):  # noqa: F811
    datos: dict[str, Any] = {
        "clave": uuid4().hex,
        "evento": "CUOTA_POR_VENCER",
        "categoria": "INFORMATIVO",
        "asunto": "Aviso del sistema",
        "texto": "Texto del sistema.",
        "id_cliente": 11,
        "monto": Decimal(monto),
    }
    with entidad.en_entidad(UNA), motor.begin() as conn:
        id_envio = service.encolar(conn, Aviso(**(datos | cambios)))
    service.despachar(UNA, id_envio)
    with entidad.en_entidad(UNA), motor.connect() as conn:
        return service.obtener(conn, id_envio)


def _rechaza(motor, sql: str, mensaje: str) -> None:  # noqa: F811
    with (
        entidad.en_entidad(UNA),
        motor.connect() as conn,
        pytest.raises(DBAPIError, match=mensaje),
    ):
        conn.exec_driver_sql(sql)


def test_solo_la_version_aprobada_se_usa_y_la_2_cierra_la_1(motor):  # noqa: F811
    primera = _crear(motor, "CUOTA_POR_VENCER")
    envio = _enviar(motor)
    assert (envio.contenidos, envio.motivo_sin_plantilla) == (
        [],
        "PLANTILLA_SIN_APROBAR",
    )
    _aprobar(motor, primera)
    envio = _enviar(motor)
    assert envio.estado == "Entregado" and envio.monto == 20
    assert envio.contenidos[0].version == 1
    assert "su cuota de 20,00 dólares" in envio.contenidos[0].texto

    segunda = _crear(motor, "CUOTA_POR_VENCER", cuerpo="Nueva. {{baja}}")
    assert _enviar(motor).contenidos[0].version == 1
    _aprobar(motor, segunda)
    una, dos = _version(motor, primera), _version(motor, segunda)
    assert una["FinUtc"] == dos["InicioUtc"] and dos["FinUtc"] is None
    assert (una["Vigente"], dos["Vigente"]) == (0, 1)
    assert _enviar(motor).contenidos[0].version == 2


def test_cada_entidad_tiene_su_propia_plantilla(motor):  # noqa: F811
    propia = _crear(motor, "DOCUMENTO_VENCIDO", cuerpo="Una. {{baja}}")
    ajena = _crear(motor, "DOCUMENTO_VENCIDO", cuerpo="Otra. {{baja}}", en=OTRA)
    _aprobar(motor, propia)
    _aprobar(motor, ajena, OTRA)
    assert (
        _version(motor, propia)["Vigente"] and _version(motor, ajena, OTRA)["Vigente"]
    )
    with entidad.en_entidad(UNA), motor.connect() as conn:
        assert plantillas_repository.version(conn, ajena) is None
        assert ajena not in {
            f["IdVersion"] for f in plantillas_repository.actuales(conn)
        }
    envio = _enviar(motor, evento="DOCUMENTO_VENCIDO")
    assert envio.contenidos[0].texto.startswith("Una.")


def test_una_vigencia_futura_no_deja_un_hueco(motor):  # noqa: F811
    primera = _crear(motor, "TARJETA_VENCIDA", cuerpo="Hoy. {{baja}}")
    _aprobar(motor, primera)
    manana = date.today() + timedelta(days=2)
    futura = _crear(motor, "TARJETA_VENCIDA", cuerpo="Luego. {{baja}}", desde=manana)
    _aprobar(motor, futura)
    assert _version(motor, primera)["FinUtc"] == _version(motor, futura)["InicioUtc"]
    texto = _enviar(motor, evento="TARJETA_VENCIDA").contenidos[0].texto
    assert texto.startswith("Hoy.")
    # Una que empieza antes deja sin efecto a la programada
    inmediata = _crear(motor, "TARJETA_VENCIDA", cuerpo="Ya. {{baja}}")
    _aprobar(motor, inmediata)
    programada = _version(motor, futura)
    assert programada["FinUtc"] == programada["InicioUtc"]


def test_la_base_protege_lo_aprobado_y_lo_enviado(motor):  # noqa: F811
    cuerpo = "Se cambió su clave. {{canal_reporte}} {{proteccion}}"
    id_version = _crear(motor, "PIN_CAMBIADO", cuerpo=cuerpo)
    tabla = "Notificaciones.PlantillaVersion"
    # Ni siquiera la base admite que la apruebe quien la escribió
    _rechaza(
        motor,
        f"UPDATE {tabla} SET Estado='Aprobada', AprobadoPor=CreadoPor, "
        "AprobadoUtc=SYSUTCDATETIME(), InicioUtc=SYSUTCDATETIME() "
        f"WHERE IdVersion={id_version}",
        "CK_PlantillaVersion_Aprobacion",
    )
    _aprobar(motor, id_version)
    donde = f"WHERE IdVersion={id_version}"
    # Sin envíos la detiene el trigger; con envíos, antes, la clave foránea
    _rechaza(motor, f"DELETE {tabla} {donde}", "no se eliminan")
    envio = _enviar(motor, evento="PIN_CAMBIADO", categoria="SEGURIDAD")
    _rechaza(motor, f"UPDATE {tabla} SET Cuerpo='Otro' {donde}", "aprobada")
    _rechaza(motor, f"DELETE {tabla} {donde}", "FK_EnvioContenido_Version")
    _rechaza(
        motor,
        "INSERT Notificaciones.PlantillaAdjunto(IdVersion, Nombre, Clave, Sha256, Tamano)"
        f" VALUES ({id_version}, 'a.pdf', 'k', REPLICATE('a', 64), 1)",
        "borrador",
    )
    for nombre in ("EnvioContenido", "EnvioComposicion"):
        _rechaza(
            motor,
            f"DELETE Notificaciones.{nombre} WHERE IdEnvio={envio.id_envio}",
            "no se modifica",
        )


def test_un_borrador_admite_adjuntos_y_uno_solo_queda_abierto(motor):  # noqa: F811
    id_version = _crear(motor, "CUOTA_POR_VENCER", canal="CORREO")
    with entidad.en_entidad(UNA), motor.begin() as conn:
        id_adjunto = plantillas_repository.insertar_adjunto(
            conn, id_version, nombre="a.pdf", clave="k", sha256="a" * 64, tamano=3
        )
        assert len(plantillas_repository.adjuntos(conn, [id_version])) == 1
        plantillas_repository.quitar_adjunto(conn, id_adjunto)
        assert plantillas_repository.adjuntos(conn, [id_version]) == []
    _rechaza(
        motor,
        "INSERT Notificaciones.PlantillaVersion(IdPlantilla, Numero, Asunto, Cuerpo, "
        "CreadoPor) SELECT IdPlantilla, 99, 'a', 'b', 7 "
        f"FROM Notificaciones.PlantillaVersion WHERE IdVersion={id_version}",
        "UX_PlantillaVersion_Abierta",
    )


def test_preferencias_y_bajas_por_entidad(motor):  # noqa: F811
    def guardar(en, cliente):
        with entidad.en_entidad(en), motor.begin() as conn:
            preferencias.guardar(
                conn,
                cliente,
                canales=["SMS"],
                hora_desde=time(0),
                hora_hasta=time(23, 59),
                monto_minimo=Decimal(100),
                por=AUTOR,
            )

    guardar(UNA, 11)
    guardar(UNA, 11)  # la segunda actualiza, no duplica
    with entidad.en_entidad(OTRA), motor.connect() as conn:
        assert preferencias.datos.preferencias(conn, 11) == {}
    with entidad.en_entidad(UNA), motor.connect() as conn:
        vista = preferencias.obtener(conn, 11)
        assert (vista["canales"], vista["monto_minimo"]) == (["SMS"], 100)
        assert vista["hora_hasta"] == time(23, 59)
    try:
        assert _enviar(motor, 20).motivo_no_envio == "MONTO_MENOR_AL_MINIMO"
        retiro = _enviar(motor, 20, evento="MOVIMIENTO_DEBITO", categoria="OPERACION")
        assert retiro.estado == "Entregado"
        for accion in ("BAJA", "ALTA"):
            with entidad.en_entidad(UNA), motor.begin() as conn:
                preferencias.suscribir(
                    conn,
                    11,
                    tipo="INFORMATIVO",
                    accion=accion,
                    medio="OFICINA",
                    referencia=None,
                    por=AUTOR,
                )
            if accion == "BAJA":
                assert _enviar(motor, 150).motivo_no_envio == "BAJA_DEL_CLIENTE"
        _rechaza(motor, "DELETE Notificaciones.Suscripcion", "altas y bajas")
        pasos: list[tuple[preferencias.Accion, str | None]] = [
            ("ALTA", "Promociones v1"),
            ("CONFIRMACION", None),
        ]
        for paso, version in pasos:
            with entidad.en_entidad(UNA), motor.begin() as conn:
                preferencias.suscribir(
                    conn,
                    11,
                    tipo="COMERCIAL",
                    accion=paso,
                    medio="OFICINA",
                    referencia="Formulario 12",
                    por=AUTOR,
                    version_texto=version,
                    otorgante="TITULAR",
                )
        with entidad.en_entidad(UNA), motor.connect() as conn:
            guardado = preferencias.obtener(conn, 11)["historial"][:2]
        assert [(h["version_texto"], h["otorgante"]) for h in guardado] == [
            ("Promociones v1", "TITULAR")
        ] * 2
        # La base tampoco admite una autorización comercial incompleta
        alta = (
            "INSERT Notificaciones.Suscripcion(IdCliente, TipoEnvio, Accion, Medio, "
            "Referencia, VersionTexto, Otorgante, IdRepresentante, RegistradoPor) "
            "VALUES (11, 'COMERCIAL', 'ALTA', 'OFICINA', 'F', {}, 7)"
        )
        for valores, regla in (
            ("NULL, 'TITULAR', NULL", "CK_Suscripcion_Autorizacion"),
            ("'v1', NULL, NULL", "CK_Suscripcion_Autorizacion"),
            ("'v1', 'OTRO', NULL", "CK_Suscripcion_Otorgante"),
            ("'v1', 'REPRESENTANTE', 11", "CK_Suscripcion_Representante"),
            ("'v1', 'REPRESENTANTE', 22", "FK_Suscripcion_Representante"),
        ):
            _rechaza(motor, alta.format(valores), regla)
    finally:
        with entidad.en_entidad(UNA), motor.begin() as conn:
            conn.exec_driver_sql("DELETE Notificaciones.PreferenciaAviso")


# REQ asvs 15.2.2
def test_las_versiones_se_leen_por_partes(motor):  # noqa: F811
    primera = _crear(motor, "CUOTA_POR_VENCER", canal="WHATSAPP")
    _aprobar(motor, primera)
    id_plantilla = _version(motor, primera)["IdPlantilla"]
    with entidad.en_entidad(UNA), motor.begin() as conn:
        for numero in range(2, 25):
            id_ = plantillas_repository.insertar_version(
                conn,
                id_plantilla,
                numero,
                {"Asunto": "a", "Cuerpo": "b", "CreadoPor": AUTOR},
            )
            if numero < 24:
                plantillas_repository.actualizar_version(
                    conn, id_, {"Estado": "Descartada"}
                )
    with entidad.en_entidad(UNA), motor.connect() as conn:
        actuales = plantillas_repository.actuales(conn, id_plantilla)
        assert [(f["Numero"], f["Vigente"]) for f in actuales] == [(24, 0), (1, 1)]
        pagina = plantillas_repository.versiones(conn, id_plantilla, 5, 10)
        assert [f["Numero"] for f in pagina] == [9, 8, 7, 6, 5]
        assert plantillas_repository.ultimo_numero(conn, id_plantilla) == (24, True)
        assert plantillas_repository.ultimo_numero(conn, 999_999) == (0, False)
    with entidad.en_entidad(OTRA), motor.connect() as conn:
        assert plantillas_repository.actuales(conn, id_plantilla) == []
        assert plantillas_repository.versiones(conn, id_plantilla, 5) == []


# REQ asvs 2.4.1
def test_las_altas_del_dia_se_cuentan_por_cliente_tipo_y_entidad(motor):  # noqa: F811
    def cuantas(en, cliente, tipo) -> int:
        with entidad.en_entidad(en), motor.connect() as conn:
            return preferencias.datos.altas_recientes(conn, cliente, tipo)

    antes = cuantas(UNA, 11, "INFORMATIVO")
    comerciales = cuantas(UNA, 11, "COMERCIAL")
    with entidad.en_entidad(UNA), motor.begin() as conn:
        for accion, hace in (("BAJA", 0), ("ALTA", 0), ("ALTA", 23), ("ALTA", 25)):
            conn.exec_driver_sql(
                "INSERT Notificaciones.Suscripcion(IdCliente, TipoEnvio, Accion, "
                "Medio, RegistradoPor, RegistradoUtc) VALUES (11, 'INFORMATIVO', ?, "
                "'OFICINA', 7, DATEADD(hour, ?, SYSUTCDATETIME()))",
                (accion, -hace),
            )
    assert cuantas(UNA, 11, "INFORMATIVO") == antes + 2
    assert cuantas(UNA, 11, "COMERCIAL") == comerciales
    assert cuantas(OTRA, 11, "INFORMATIVO") == 0


# REQ asvs 15.2.2
def test_la_limpieza_reconoce_los_pdf_de_plantillas_en_uso(motor):  # noqa: F811
    id_version = _crear(
        motor, "CAMPANA_COMERCIAL", cuerpo="Hola. {{baja}}", canal="CORREO"
    )
    with entidad.en_entidad(UNA), motor.begin() as conn:
        plantillas_repository.insertar_adjunto(
            conn, id_version, nombre="a.pdf", clave="EnUso", sha256="b" * 64, tamano=3
        )
    with entidad.en_entidad(UNA), motor.connect() as conn:
        # Distingue mayúsculas: «enuso» es otro archivo
        assert archivos_huerfanos._de_plantillas(
            conn, ["EnUso", "enuso", "suelto"]
        ) == {"EnUso"}


# REQ asvs 5.2.4
def test_la_cuota_cuenta_lo_que_subio_cada_persona(motor):  # noqa: F811
    def cuantos(por: int, en: entidad.Entidad = UNA) -> int:
        with entidad.en_entidad(en), motor.connect() as conn:
            return plantillas_repository.adjuntos_recientes(conn, por, 30)

    id_version = _crear(
        motor, "DOCUMENTO_VENCIDO", cuerpo="Hola. {{baja}}", canal="CORREO"
    )
    antes = cuantos(AUTOR)
    with entidad.en_entidad(UNA), motor.begin() as conn:
        for sha, dias in (("d", 0), ("e", 29), ("f", 31)):
            conn.exec_driver_sql(
                "INSERT Notificaciones.PlantillaAdjunto(IdVersion, Nombre, Clave, "
                "Sha256, Tamano, CreadoUtc) VALUES (?, 'a.pdf', ?, ?, 3, "
                "DATEADD(day, ?, SYSUTCDATETIME()))",
                (id_version, f"cuota-{sha}", sha * 64, -dias),
            )
    assert cuantos(AUTOR) == antes + 2
    assert cuantos(APROBADOR) == 0
    assert cuantos(AUTOR, OTRA) == 0


# REQ asvs 5.2.4
def test_las_cargas_de_una_persona_pasan_de_una_en_una(motor):  # noqa: F811
    with entidad.en_entidad(UNA), motor.begin() as primera, motor.begin() as segunda:
        assert plantillas_repository.reservar_cuota(primera, AUTOR)
        # Otra persona no espera
        assert plantillas_repository.reservar_cuota(segunda, APROBADOR)
        assert not plantillas_repository.reservar_cuota(segunda, AUTOR)
    with entidad.en_entidad(UNA), motor.begin() as conn:
        assert plantillas_repository.reservar_cuota(conn, AUTOR)


def test_con_datos_la_reversa_se_niega(motor):  # noqa: F811
    _crear(motor, "CAMPANA_COMERCIAL", cuerpo="Campaña. {{baja}}")
    with (
        entidad.en_entidad(UNA),
        pytest.raises(DBAPIError, match="No se pueden descartar"),
    ):
        _migrar(motor, _PLANTILLAS, "down")
