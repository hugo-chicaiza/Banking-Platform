"""F-03 en todos los módulos: sesión obligatoria, roles de cada tarea y auditoría de
los accesos denegados.

Las rutas salen del OpenAPI de la app, así que una ruta nueva sin require_auth hace
fallar test_toda_ruta_de_la_api_exige_sesion.
"""

import re
from dataclasses import replace

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa, seguridad
from app.core.security import plataforma
from app.core.security.auth import ROLES, Usuario, require_auth
from app.core.security.permisos import PERMISOS
from app.main import app
from app.modules.tarjetas import pruebas_router as tarjetas_pruebas
from app.modules.tarjetas import router as tarjetas_router
from tests.sesion import USUARIO, simular_sesion, usuario_con_roles

CONSULTA_PRODUCTOS = PERMISOS["prd-consultar"]

AUTH = ()  # Cualquier usuario autenticado, sin rol específico
_PUBLICAS = {
    ("POST", "/api/v1/verificacion/documentos"),
    ("GET", "/api/v1/institucion"),  # #353: solo nombre/web, sin ficha legal ni sesión.
    ("GET", "/api/v1/auth/login"),
    ("GET", "/api/v1/auth/callback"),
    ("POST", "/api/v1/auth/logout"),  # AUT-03: idempotente, sin sesión responde 200
}
# ATM usa credencial de terminal y/o JWT propios, sin sesión WorkOS.
_TERMINALES = {
    ("POST", "/api/v1/atm/auth"),
    ("POST", "/api/v1/atm/logout"),
    ("POST", "/api/v1/atm/consulta-saldo"),
    ("POST", "/api/v1/atm/cambio-pin"),
    ("POST", "/api/v1/atm/transferencias"),
    ("POST", "/api/v1/atm/reversos"),
    ("POST", "/api/v1/atm/retiros"),
    ("GET", "/api/v1/atm/movimientos"),
}
_VALORES_PATH = {
    "codigo_pais": "ECU",
    "clave": "PARAMETRO_QA",
    "fecha": "2026-11-04",
    "id_agencia": "002",
    "idIntencion": "00000000-0000-0000-0000-000000000001",
}

# Roles de cada tarea (GitHubProject_Files)
# Ningún rol las abre: exigen la concesión de administrador de plataforma
# (tests/unit/test_plataforma_entidades.py)
_PLATAFORMA = {
    ("POST", "/api/v1/catalogos/ciiu/importaciones"),
    ("POST", "/api/v1/catalogos/ciiu/importaciones/{id_carga}/aplicar"),
    ("POST", "/api/v1/catalogos/geografia/importaciones"),
    ("POST", "/api/v1/catalogos/geografia/importaciones/{id_carga}/aplicar"),
    ("POST", "/api/v1/catalogos/oficiales/{catalogo}/importaciones"),
    ("POST", "/api/v1/catalogos/oficiales/importaciones/{id_carga}/aplicar"),
    ("GET", "/api/v1/plataforma/entidades"),
    ("POST", "/api/v1/plataforma/entidades"),
    ("PATCH", "/api/v1/plataforma/entidades/{idEntidad}"),
    ("POST", "/api/v1/plataforma/entidades/{idEntidad}/organizacion"),
    ("POST", "/api/v1/plataforma/entidades/{idEntidad}/inicializacion"),
    ("GET", "/api/v1/plataforma/entidades/{idEntidad}/administradores"),
    ("POST", "/api/v1/plataforma/entidades/{idEntidad}/administradores"),
    (
        "POST",
        "/api/v1/plataforma/entidades/{idEntidad}/administradores/{idUsuario}/invitacion",
    ),
    ("GET", "/api/v1/plataforma/entidades/{idEntidad}/modulos"),
    ("PUT", "/api/v1/plataforma/entidades/{idEntidad}/modulos"),
    ("GET", "/api/v1/plataforma/modulos"),
}
LECTURA_CONTABLE = ("CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR")
EDICION_PLANTILLAS = ("CONTADOR", "ADMIN", "SUPERVISOR")
ESCRITURA_CONTABLE = ("CONTADOR", "ADMIN", "SUPERVISOR")
ROLES_POR_RUTA: dict[tuple[str, str], tuple[str, ...]] = {
    # La sesión común se valida primero. La agencia y los permisos efectivos
    # interbancarios se comprueban mediante E0-08 y el servicio del módulo.
    ("POST", "/api/v1/caja/ficha-socio/consulta"): ("CAJERO",),
    ("POST", "/api/v1/caja/ficha-socio/finalizar"): ("CAJERO",),
    ("POST", "/api/v1/caja/ficha-socio/revelacion/desafio"): ("CAJERO",),
    ("POST", "/api/v1/caja/ficha-socio/revelacion"): ("CAJERO",),
    ("POST", "/api/v1/caja/cuentas-destino/consulta"): ("CAJERO",),
    ("POST", "/api/v1/caja/jornadas/{idJornada}/transferencias"): ("CAJERO",),
    ("POST", "/api/v1/caja/jornadas/{idJornada}/aportes"): ("CAJERO",),
    ("GET", "/api/v1/caja/cuentas/{idCuenta}/certificados"): ("CAJERO",),
    ("GET", "/api/v1/parametros/limites-operacion"): ("ADMIN", "SUPERVISOR", "ASESOR"),
    ("GET", "/api/v1/parametros/limites-operacion/acumulado"): ("ADMIN",),
    ("GET", "/api/v1/parametros/limites-operacion/grupos"): (
        "ADMIN",
        "SUPERVISOR",
        "ASESOR",
    ),
    ("POST", "/api/v1/parametros/limites-operacion"): ("ADMIN",),
    ("PATCH", "/api/v1/parametros/limites-operacion/{id_limite}"): ("ADMIN",),
    ("GET", "/api/v1/institucion/sesion"): AUTH,
    ("GET", "/api/v1/parametros/tema"): AUTH,
    ("GET", "/api/v1/parametros/personalizacion/etiquetas/{idioma}"): AUTH,
    (
        "GET",
        "/api/v1/parametros/personalizacion/ayuda/{pantalla}/{version}/{idioma}",
    ): AUTH,
    ("PUT", "/api/v1/parametros/personalizacion/etiquetas/{clave}/{idioma}"): (
        "ADMIN",
    ),
    ("PUT", "/api/v1/parametros/personalizacion/ayuda/{pantalla}/{version}/{idioma}"): (
        "ADMIN",
    ),
    ("GET", "/api/v1/parametros/personalizacion/comprobantes/ventanilla"): ("ADMIN",),
    ("PUT", "/api/v1/parametros/personalizacion/comprobantes/ventanilla"): ("ADMIN",),
    ("GET", "/api/v1/parametros"): AUTH,
    ("GET", "/api/v1/parametros/{clave}"): AUTH,
    ("POST", "/api/v1/parametros/{clave}/valores"): AUTH,
    ("DELETE", "/api/v1/parametros/{clave}/valores/{id_valor}"): AUTH,
    ("PATCH", "/api/v1/parametros/{clave}/valores/{id_valor}"): AUTH,
    # E0-08 usa permisos efectivos por operacion y propiedad; no un rol fijo.
    ("GET", "/api/v1/aprobaciones"): AUTH,
    ("POST", "/api/v1/aprobaciones"): AUTH,
    ("GET", "/api/v1/aprobaciones/accesos"): AUTH,
    ("GET", "/api/v1/aprobaciones/notificaciones"): AUTH,
    ("POST", "/api/v1/aprobaciones/historial/busqueda"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("POST", "/api/v1/aprobaciones/indicadores"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("GET", "/api/v1/aprobaciones/{idSolicitud}"): AUTH,
    ("GET", "/api/v1/caja/solicitudes/{idSolicitud}"): AUTH,
    ("POST", "/api/v1/aprobaciones/{idSolicitud}/aprobar"): AUTH,
    ("POST", "/api/v1/aprobaciones/{idSolicitud}/rechazar"): AUTH,
    ("POST", "/api/v1/aprobaciones/{idSolicitud}/cerrar-fallida"): AUTH,
    ("POST", "/api/v1/aprobaciones/{idSolicitud}/revocar"): AUTH,
    ("POST", "/api/v1/aprobaciones/{idSolicitud}/cancelar"): AUTH,
    ("POST", "/api/v1/boveda/bovedas/{idBoveda}/solicitudes-movimiento"): (
        "SUPERVISOR",
        "CAJERO",
        "ADMIN",
    ),
    ("GET", "/api/v1/boveda/bovedas/{idBoveda}/destinos"): (
        "SUPERVISOR",
        "CAJERO",
        "ADMIN",
    ),
    ("GET", "/api/v1/boveda/solicitudes-movimiento"): (
        "SUPERVISOR",
        "CAJERO",
        "CONTADOR",
        "AUDITOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/boveda/solicitudes-movimiento/{idSolicitudMovimiento}"): (
        "SUPERVISOR",
        "CAJERO",
        "CONTADOR",
        "AUDITOR",
        "ADMIN",
    ),
    (
        "POST",
        "/api/v1/boveda/solicitudes-movimiento/{idSolicitudMovimiento}/aprobacion",
    ): ("SUPERVISOR", "ADMIN"),
    ("POST", "/api/v1/boveda/solicitudes-movimiento/{idSolicitudMovimiento}/rechazo"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    (
        "POST",
        "/api/v1/boveda/solicitudes-movimiento/{idSolicitudMovimiento}/cancelacion",
    ): ("SUPERVISOR", "CAJERO", "ADMIN"),
    **{
        (
            "POST",
            f"/api/v1/boveda/solicitudes-movimiento/{{idSolicitudMovimiento}}/{etapa}",
        ): ("SUPERVISOR", "ADMIN")
        for etapa in ("despacho", "recepcion", "devolucion", "cierre")
    },
    ("GET", "/api/v1/parametros/comisiones"): ("ADMIN", "SUPERVISOR", "ASESOR"),
    ("GET", "/api/v1/parametros/comisiones/{idComision}/tarifa"): (
        "ADMIN",
        "SUPERVISOR",
        "ASESOR",
    ),
    ("GET", "/api/v1/parametros/comisiones/{idComision}/impuestos"): (
        "ADMIN",
        "SUPERVISOR",
        "ASESOR",
    ),
    ("POST", "/api/v1/parametros/comisiones/{idComision}/impuestos"): ("ADMIN",),
    ("POST", "/api/v1/parametros/comisiones"): ("ADMIN",),
    # E1-11 (#368): los feriados mueven el calendario contable
    ("GET", "/api/v1/parametros/feriados"): ("ADMIN", "SUPERVISOR", "CONTADOR"),
    ("POST", "/api/v1/parametros/feriados"): ("ADMIN", "SUPERVISOR", "CONTADOR"),
    ("PATCH", "/api/v1/parametros/feriados/{id_feriado}"): (
        "ADMIN",
        "SUPERVISOR",
        "CONTADOR",
    ),
    ("DELETE", "/api/v1/parametros/feriados/{id_feriado}"): (
        "ADMIN",
        "SUPERVISOR",
        "CONTADOR",
    ),
    ("PATCH", "/api/v1/parametros/comisiones/{idComision}"): ("ADMIN",),
    # PAR-I03 (#867): series de tasas e índices
    ("GET", "/api/v1/parametros/series-indices"): ("ADMIN", "SUPERVISOR", "ASESOR"),
    ("POST", "/api/v1/parametros/series-indices"): ("ADMIN",),
    ("GET", "/api/v1/parametros/series-indices/{codigo}/valores"): (
        "ADMIN",
        "SUPERVISOR",
        "ASESOR",
    ),
    ("POST", "/api/v1/parametros/series-indices/{codigo}/valores"): ("ADMIN",),
    ("GET", "/api/v1/parametros/exoneraciones"): ("ADMIN", "SUPERVISOR", "ASESOR"),
    ("POST", "/api/v1/parametros/exoneraciones"): ("ADMIN",),
    ("PATCH", "/api/v1/parametros/exoneraciones/{idExoneracion}"): ("ADMIN",),
    ("GET", "/api/v1/boveda/bovedas"): ("CAJERO", "SUPERVISOR", "CONTADOR", "ADMIN"),
    ("GET", "/api/v1/boveda/bovedas/{idBoveda}"): (
        "CAJERO",
        "SUPERVISOR",
        "CONTADOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/boveda/bovedas/{idBoveda}/movimientos"): (
        "SUPERVISOR",
        "CONTADOR",
        "AUDITOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/boveda/bovedas/{idBoveda}/movimientos"): ("SUPERVISOR", "ADMIN"),
    ("POST", "/api/v1/boveda/bovedas/{idBoveda}/arqueos"): ("SUPERVISOR", "ADMIN"),
    ("POST", "/api/v1/boveda/arqueos/{idArqueoBoveda}/resolucion-novedad"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/boveda/bovedas/{idBoveda}/arqueos"): (
        "SUPERVISOR",
        "CONTADOR",
        "AUDITOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/boveda/arqueos/{idArqueoBoveda}/aprobacion"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/auth/me"): AUTH,
    ("GET", "/api/v1/auth/sesion"): AUTH,
    ("GET", "/api/v1/auth/atajos"): AUTH,
    ("PUT", "/api/v1/auth/atajos"): AUTH,
    # AUT-05..09 (C-05): usuarios internos
    ("GET", "/api/v1/usuarios"): ("ADMIN",),
    ("POST", "/api/v1/usuarios/busqueda"): ("ADMIN",),
    ("POST", "/api/v1/usuarios"): ("ADMIN",),
    ("GET", "/api/v1/usuarios/{idUsuario}"): ("ADMIN",),
    ("PATCH", "/api/v1/usuarios/{idUsuario}"): ("ADMIN",),
    ("PUT", "/api/v1/usuarios/{idUsuario}/roles"): ("ADMIN",),
    ("POST", "/api/v1/usuarios/directorio/sincronizar"): ("ADMIN",),
    ("POST", "/api/v1/usuarios/directorio/movimientos"): ("ADMIN",),
    ("GET", "/api/v1/usuarios/{idUsuario}/excepcion-mfa"): ("ADMIN",),
    ("POST", "/api/v1/usuarios/{idUsuario}/excepcion-mfa"): ("ADMIN",),
    ("GET", "/api/v1/usuarios/acceso/politica"): ("ADMIN",),
    ("GET", "/api/v1/usuarios/{idUsuario}/acceso"): ("ADMIN",),
    ("POST", "/api/v1/usuarios/{idUsuario}/acceso/desbloquear"): ("ADMIN",),
    **{
        ("GET", f"/api/v1/catalogos/{ruta}"): AUTH
        for ruta in (
            "paises",
            "paises/{codigo_pais}/ciudades",
            "cantones",
            "cantones/{canton}/parroquias",
            "redes",
            "sistemas-amortizacion",
            "tasas-interes",
            "comisiones",
            "seguros",
            "actividades-economicas",
            "tipos-antecedente",
            "tipos-direccion",
            "tipos-documento",
            "tipos-relacion-cliente",
            "denominaciones",
            "agencias",
            "productos",
            "canales",
            "tipos-credito",
            "tipos-movimiento-caja",
            "tipos-retencion",
            "motivos-estado-tarjeta/vigentes",
        )
    },
    ("POST", "/api/v1/contabilidad/cortes-e201"): ("CONTADOR",),
    ("GET", "/api/v1/contabilidad/cortes-e201/contexto"): ("CONTADOR", "ADMIN"),
    ("GET", "/api/v1/contabilidad/cortes-e201/{id_plan}"): ("CONTADOR", "ADMIN"),
    ("GET", "/api/v1/contabilidad/fechas-contables/actual"): AUTH,
    ("GET", "/api/v1/contabilidad/fechas-contables/{fecha}"): AUTH,
    ("GET", "/api/v1/contabilidad/cuentas-contables"): (
        "CONTADOR",
        "AUDITOR",
        "ADMIN",
        "SUPERVISOR",
    ),
    # #206: escritura del plan de cuentas: CONTADOR, ADMIN y SUPERVISOR (AUDITOR lee)
    ("POST", "/api/v1/contabilidad/cuentas-contables"): ESCRITURA_CONTABLE,
    ("PATCH", "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}"): (
        ESCRITURA_CONTABLE
    ),
    ("PATCH", "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}/estado"): (
        ESCRITURA_CONTABLE
    ),
    ("DELETE", "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}"): (
        ESCRITURA_CONTABLE
    ),
    ("GET", "/api/v1/contabilidad/asientos"): (
        "CONTADOR",
        "AUDITOR",
        "ADMIN",
        "SUPERVISOR",
    ),
    ("GET", "/api/v1/contabilidad/asientos/{idAsiento}"): (
        "CONTADOR",
        "AUDITOR",
        "ADMIN",
        "SUPERVISOR",
    ),
    # E4-02 (#453, #454): libro mayor y balance de comprobación
    ("GET", "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}/mayor"): (
        LECTURA_CONTABLE
    ),
    ("GET", "/api/v1/contabilidad/balance-comprobacion"): LECTURA_CONTABLE,
    ("GET", "/api/v1/contabilidad/apertura"): LECTURA_CONTABLE,
    # #455: exportación del libro diario y del mayor
    ("GET", "/api/v1/contabilidad/asientos/export"): LECTURA_CONTABLE,
    (
        "GET",
        "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}/mayor/export",
    ): LECTURA_CONTABLE,
    # E4-04 (#383): asientos manuales, mismos roles que la escritura de cuentas
    # E4-06 (#384): cierre diario
    ("GET", "/api/v1/contabilidad/cierres-diarios/pendiente"): ESCRITURA_CONTABLE,
    ("POST", "/api/v1/contabilidad/cierres-diarios"): ESCRITURA_CONTABLE,
    ("GET", "/api/v1/contabilidad/periodos/{anio}/{mes}/cierre"): ESCRITURA_CONTABLE,
    ("POST", "/api/v1/contabilidad/periodos/{anio}/{mes}/cierre"): ESCRITURA_CONTABLE,
    ("POST", "/api/v1/contabilidad/aprobacion-estados"): ("CONTADOR",),
    ("GET", "/api/v1/contabilidad/redenciones-aportes/control-anual"): (
        "CONTADOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/contabilidad/redenciones-aportes/asignacion"): ("CONTADOR",),
    ("GET", "/api/v1/cuentas/{idCuenta}/liquidacion-aportes"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("POST", "/api/v1/cuentas/{idCuenta}/liquidacion-aportes"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/cuentas/{idCuenta}/liquidacion-aportes/pago-ahorro"): (
        "ASESOR",
        "ADMIN",
    ),
    (
        "GET",
        "/api/v1/contabilidad/periodos/{anio}/{mes}/seguro-depositos",
    ): ESCRITURA_CONTABLE,
    # E2-04 (#373): tipos de asiento y conceptos contables
    ("GET", "/api/v1/contabilidad/tipos-asiento"): LECTURA_CONTABLE,
    (
        "PATCH",
        "/api/v1/contabilidad/tipos-asiento/{idTipoAsiento}",
    ): EDICION_PLANTILLAS,
    ("GET", "/api/v1/contabilidad/conceptos"): LECTURA_CONTABLE,
    ("POST", "/api/v1/contabilidad/conceptos"): EDICION_PLANTILLAS,
    (
        "PATCH",
        "/api/v1/contabilidad/conceptos/{idConceptoContable}",
    ): EDICION_PLANTILLAS,
    ("POST", "/api/v1/contabilidad/asientos"): ESCRITURA_CONTABLE,
    ("PUT", "/api/v1/contabilidad/asientos/{idAsiento}"): ESCRITURA_CONTABLE,
    ("POST", "/api/v1/contabilidad/asientos/{idAsiento}/envio"): ESCRITURA_CONTABLE,
    ("POST", "/api/v1/contabilidad/asientos/{idAsiento}/anulacion"): ESCRITURA_CONTABLE,
    ("POST", "/api/v1/contabilidad/asientos/{idAsiento}/reverso"): ESCRITURA_CONTABLE,
    ("POST", "/api/v1/contabilidad/apertura/confirmacion"): ESCRITURA_CONTABLE,
    ("PATCH", "/api/v1/agencias/{id_agencia}/estado"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/entidad"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/organizacion/entidad"): ("ADMIN",),
    ("PATCH", "/api/v1/organizacion/entidad"): ("ADMIN",),
    ("POST", "/api/v1/clientes/validaciones/documento"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/validaciones/parecidos"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/reincorporaciones"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/alta-temporal"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/alta-temporal/clases"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/alta-temporal/{tramite}/archivos"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/alta-temporal/{tramite}/confirmacion"): (
        "ASESOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/registro/requisitos"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/registro/tutores/{idTutor}/correo"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/busqueda"): ("ASESOR", "CAJERO", "SUPERVISOR", "ADMIN"),
    ("POST", "/api/v1/clientes/busqueda/exportacion"): ("SUPERVISOR", "ADMIN"),
    ("POST", "/api/v1/clientes/{idCliente}/revelacion/desafio"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/revelacion"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("PATCH", "/api/v1/clientes/{idCliente}"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/campos-adicionales"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("PUT", "/api/v1/clientes/{idCliente}/campos-adicionales"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/consultas-externas"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/consultas-externas"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/{idCliente}/consultas-externas/consentimientos"): (
        "ASESOR",
        "ADMIN",
    ),
    (
        "DELETE",
        "/api/v1/clientes/{idCliente}/consultas-externas/consentimientos/{idConsentimiento}",
    ): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/campos-adicionales/personales"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("PUT", "/api/v1/clientes/{idCliente}/campos-adicionales/personales"): (
        "ASESOR",
        "ADMIN",
    ),
    (
        "POST",
        "/api/v1/clientes/{idCliente}/campos-adicionales/personales/revelacion",
    ): ("ASESOR", "SUPERVISOR", "ADMIN"),
    (
        "POST",
        "/api/v1/clientes/{idCliente}/campos-adicionales/personales/revelacion/desafio",
    ): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("PATCH", "/api/v1/clientes/{idCliente}/estado"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/historial"): (
        "SUPERVISOR",
        "AUDITOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/perfil"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/archivos"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/archivos/clases"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/{idCliente}/archivos"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/archivos/{idArchivo}/contenido"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/documentos"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/documentos"): ("ASESOR", "ADMIN"),
    ("PATCH", "/api/v1/clientes/{idCliente}/documentos/{idDocumento}"): (
        "ASESOR",
        "ADMIN",
    ),
    ("PUT", "/api/v1/clientes/{idCliente}/documentos/{idDocumento}/principal"): (
        "ASESOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/relaciones/firmantes"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/relaciones/firmantes"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/relaciones/personales"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/relaciones/personales"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/relaciones/representacion"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/relaciones/representacion"): (
        "ASESOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/relaciones/personales/{idRelacion}/fin"): (
        "ASESOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/relaciones/firmantes/{idRelacion}/fin"): (
        "ASESOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/relaciones/tutor"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/relaciones/tutor"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/{idCliente}/relaciones/tutor/relevo"): (
        "ASESOR",
        "ADMIN",
    ),
    (
        "GET",
        "/api/v1/clientes/{idCliente}/relaciones/tutor/candidatos/{idTutor}/correo",
    ): (
        "ASESOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/contacto-tutor"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/contacto-tutor/revision"): (
        "ASESOR",
        "ADMIN",
    ),
    ("PUT", "/api/v1/clientes/{idCliente}/contacto-tutor"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/clientes/{idCliente}/direcciones"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/{idCliente}/direcciones"): ("ASESOR", "ADMIN"),
    ("PATCH", "/api/v1/clientes/{idCliente}/direcciones/{idDireccion}"): (
        "ASESOR",
        "ADMIN",
    ),
    ("DELETE", "/api/v1/clientes/{idCliente}/direcciones/{idDireccion}"): (
        "ASESOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/emails"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/emails"): ("ASESOR", "ADMIN"),
    ("DELETE", "/api/v1/clientes/{idCliente}/emails/{idEmail}"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/{idCliente}/email/verificacion"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/clientes/{idCliente}/emails/{idEmail}/verificacion"): (
        "ASESOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/evaluaciones-riesgo"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/evaluaciones-riesgo/estado"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/clientes/{idCliente}/evaluaciones-riesgo/reevaluaciones"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/habilitacion"): (
        "ASESOR",
        "SUPERVISOR",
        "AUDITOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/clientes/{idCliente}/evaluaciones-riesgo"): (
        "ASESOR",
        "SUPERVISOR",
        "AUDITOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/tipos/{idTipoCredito}/condiciones"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/creditos/clientes/{idCliente}/situacion-financiera/vigente"): (
        "ASESOR",
        "APROBADOR_CREDITO",
        "ADMIN",
    ),
    ("POST", "/api/v1/creditos/clientes/{idCliente}/situacion-financiera"): (
        "ASESOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/creditos/simulaciones"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/creditos/{idCredito}/refinanciaciones/cotizacion"): (),
    ("POST", "/api/v1/creditos/{idCredito}/refinanciaciones"): (),
    ("POST", "/api/v1/creditos/{idCredito}/refinanciaciones/{idRevision}/decision"): (
        "APROBADOR_CREDITO",
    ),
    ("POST", "/api/v1/creditos/{idCredito}/refinanciaciones/{idRevision}/aplicacion"): (
        "APROBADOR_CREDITO",
    ),
    ("GET", "/api/v1/creditos/refinanciaciones/pendientes"): ("APROBADOR_CREDITO",),
    ("GET", "/api/v1/creditos/{idCredito}/pagos/previsualizacion"): ("CAJERO",),
    ("GET", "/api/v1/creditos/{idCredito}/certificado-cancelacion"): ("CAJERO",),
    ("GET", "/api/v1/creditos/solicitudes"): ("ASESOR", "ADMIN", "APROBADOR_CREDITO"),
    ("POST", "/api/v1/creditos/solicitudes"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/resolucion"): (
        "APROBADOR_CREDITO",
    ),
    ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/confirmacion-condiciones"): (
        "ASESOR",
    ),
    ("GET", "/api/v1/creditos/garantes"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/creditos/garantes"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/creditos/garantes/{idGarante}/bienes"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/creditos/garantes/{idGarante}/bienes"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales"): (
        "ASESOR",
        "ADMIN",
    ),
    ("PUT", "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales"): (
        "ASESOR",
        "ADMIN",
    ),
    (
        "GET",
        "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales/personales",
    ): (
        "ASESOR",
        "ADMIN",
    ),
    (
        "PUT",
        "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales/personales",
    ): (
        "ASESOR",
        "ADMIN",
    ),
    (
        "POST",
        "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales/personales/revelacion",
    ): ("ASESOR", "ADMIN"),
    (
        "POST",
        "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales/personales/revelacion/desafio",
    ): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/garantes"): (
        "ASESOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/desistimiento"): (
        "ASESOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}"): (
        "ASESOR",
        "ADMIN",
        "APROBADOR_CREDITO",
    ),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/expediente-aprobacion"): (
        "APROBADOR_CREDITO",
    ),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/planes"): (
        "ASESOR",
        "ADMIN",
        "APROBADOR_CREDITO",
    ),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/planes/{version}"): (
        "ASESOR",
        "ADMIN",
        "APROBADOR_CREDITO",
    ),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/resolucion"): (
        "ASESOR",
        "ADMIN",
        "APROBADOR_CREDITO",
    ),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/firmas"): ("ASESOR",),
    (
        "GET",
        "/api/v1/creditos/solicitudes/{idSolicitud}/planes/{version}/instrumentos-demo/{tipo}",
    ): ("ASESOR",),
    (
        "POST",
        "/api/v1/creditos/solicitudes/{idSolicitud}/planes/{version}/instrumentos-demo/{tipo}",
    ): ("ASESOR",),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/requisitos-desembolso"): (
        "ASESOR",
    ),
    (
        "POST",
        "/api/v1/creditos/solicitudes/{idSolicitud}/firmas/{version}/{tipo}/archivo-fisico",
    ): ("ASESOR",),
    (
        "POST",
        "/api/v1/creditos/solicitudes/{idSolicitud}/firmas/{version}/{tipo}/pdf",
    ): ("ASESOR",),
    (
        "POST",
        "/api/v1/creditos/solicitudes/{idSolicitud}/planes/{version}/evidencias-desembolso/{tipo}",
    ): ("ASESOR",),
    ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/desembolso"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/desembolso"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/solicitudes/desembolsos/pendientes"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/desembolso/reverso"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    (
        "POST",
        "/api/v1/creditos/solicitudes/{idSolicitud}/planes/{version}/evidencias-desembolso/{tipo}/validacion",
    ): ("SUPERVISOR", "ADMIN"),
    ("GET", "/api/v1/creditos/{idCredito}/pagos/cancelacion/previsualizacion"): (
        "CAJERO",
    ),
    ("POST", "/api/v1/creditos/{idCredito}/pagos"): ("CAJERO",),
    ("PUT", "/api/v1/creditos/{idCredito}/debito-automatico"): ("SUPERVISOR",),
    ("GET", "/api/v1/creditos/{idCredito}/pagos/abono/previsualizacion"): ("CAJERO",),
    ("GET", "/api/v1/creditos/{idCredito}/pagos/abonos"): ("CAJERO",),
    ("GET", "/api/v1/creditos/{idCredito}/pagos/abonos/{version}/plan"): ("CAJERO",),
    ("POST", "/api/v1/creditos/{idCredito}/pagos/cancelacion/efectivo"): ("CAJERO",),
    ("GET", "/api/v1/creditos/{idCredito}/seguimiento"): (
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/{idCredito}/operaciones"): (
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/{idCredito}/expediente"): (
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/clientes/{idCliente}/cartera"): (
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/{idCredito}/planes/{version}"): (
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/{idCredito}/mora"): (
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/{idCredito}/liquidacion"): (
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/historial"): (
        "ASESOR",
        "ADMIN",
        "APROBADOR_CREDITO",
    ),
    ("POST", "/api/v1/creditos/buro/consultas"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/creditos/clientes/{idCliente}/buro/vigente"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/creditos/configuracion/{clase}"): PERMISOS["prd-consultar"],
    ("PUT", "/api/v1/creditos/configuracion/{clase}"): ("ADMIN",),
    ("GET", "/api/v1/creditos/niveles-aprobacion"): PERMISOS["prd-consultar"],
    ("GET", "/api/v1/creditos/parametros-politica"): (
        "ADMIN",
        "SUPERVISOR",
        "APROBADOR_CREDITO",
    ),
    ("PUT", "/api/v1/creditos/parametros-politica/{clave}"): ("ADMIN",),
    ("POST", "/api/v1/cuentas"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/cuentas/{idCuenta}/cierre"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("POST", "/api/v1/cuentas/{idCuenta}/cierre"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/cuentas/{idCuenta}/cierre/liquidacion-intereses"): (
        "ASESOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/certificados-aportacion"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    (
        "POST",
        "/api/v1/cuentas/{idCuenta}/certificados-aportacion/{idCertificado}/copias",
    ): ("ASESOR", "CAJERO", "SUPERVISOR", "ADMIN"),
    ("GET", "/api/v1/cuentas/{idCuenta}/certificado-cierre"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/retenciones"): ("SUPERVISOR", "CUMPLIMIENTO"),
    ("POST", "/api/v1/cuentas/{idCuenta}/retenciones"): ("SUPERVISOR", "CUMPLIMIENTO"),
    ("POST", "/api/v1/cuentas/{idCuenta}/retenciones/{idRet}/liberacion"): (
        "SUPERVISOR",
        "CUMPLIMIENTO",
    ),
    ("POST", "/api/v1/cuentas/{idCuenta}/retenciones/{idRet}/ejecucion"): (
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/subproductos-destino"): ("ASESOR",),
    ("POST", "/api/v1/cuentas/{idCuenta}/subproducto"): ("ASESOR",),
    ("GET", "/api/v1/cuentas/{idCuenta}/formulario-apertura"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/cuentas/{idCuenta}/autorizados"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/cuentas/{idCuenta}/autorizados/{idAut}/fin"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/cuentas/{idCuenta}/eventos"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("POST", "/api/v1/cuentas/{idCuenta}/anulacion"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/cuentas"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("POST", "/api/v1/cuentas/{idCuenta}/revelacion/desafio"): (
        "SUPERVISOR",
        "CUMPLIMIENTO",
    ),
    ("POST", "/api/v1/cuentas/{idCuenta}/revelacion"): ("SUPERVISOR", "CUMPLIMIENTO"),
    ("POST", "/api/v1/cuentas/busqueda"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/intereses"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/saldo"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/autorizados"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/movimientos"): (
        "ASESOR",
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
        "CUMPLIMIENTO",
    ),
    ("PATCH", "/api/v1/cuentas/{idCuenta}/estado"): (
        "ASESOR",
        "SUPERVISOR",
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/catalogos/motivos-bloqueo"): (
        "ASESOR",
        "SUPERVISOR",
        "CUMPLIMIENTO",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/cupos"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("PUT", "/api/v1/cuentas/{idCuenta}/cupos/{idCanal}"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/cuentas/{idCuenta}/cupos/{idCanal}/historial"): (
        "SUPERVISOR",
        "AUDITOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/tarjetas"): ("ASESOR", "ADMIN"),
    ("GET", "/api/v1/tarjetas"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("GET", "/api/v1/tarjetas/{idTarjeta}"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("GET", "/api/v1/tarjetas/por-renovar"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("POST", "/api/v1/tarjetas/{idTarjeta}/estado"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("POST", "/api/v1/tarjetas/{idTarjeta}/pin"): ("ASESOR", "ADMIN"),
    ("PATCH", "/api/v1/tarjetas/{idTarjeta}/envio"): ("ASESOR", "SUPERVISOR", "ADMIN"),
    ("GET", "/api/v1/tarjetas/{idTarjeta}/sobre-pin"): (
        "ASESOR",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/tarjetas/{idTarjeta}/historial"): (
        "SUPERVISOR",
        "AUDITOR",
        "ADMIN",
    ),
    # CAJ-01: listado de cajas físicas
    ("GET", "/api/v1/caja/cajas-fisicas"): (
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
    ),
    # Máximo de efectivo de una caja: solicitud a la cola E1-10
    ("POST", "/api/v1/caja/cajas-fisicas"): ("ADMIN",),
    ("PUT", "/api/v1/caja/cajas-fisicas/{idCajaFisica}/limite-efectivo"): ("ADMIN",),
    ("PATCH", "/api/v1/caja/cajas-fisicas/{idCajaFisica}/estado"): ("ADMIN",),
    # CAJ-02: consulta de jornadas
    ("GET", "/api/v1/caja/jornadas"): (
        "SUPERVISOR",
        "CONTADOR",
        "AUDITOR",
        "ADMIN",
    ),
    # E7-12: fin de día de la agencia
    ("GET", "/api/v1/caja/agencias/{idAgencia}/fin-de-dia"): (
        "SUPERVISOR",
        "CONTADOR",
        "AUDITOR",
    ),
    # CAJ-05:
    ("GET", "/api/v1/caja/jornadas/{idJornada}"): (
        "CAJERO",
        "SUPERVISOR",
        "CONTADOR",
    ),
    # CAJ-08
    ("GET", "/api/v1/caja/jornadas/{idJornada}/dotaciones"): (
        "CAJERO",
        "SUPERVISOR",
        "CONTADOR",
    ),
    # CAJ-12
    ("GET", "/api/v1/caja/jornadas/{idJornada}/movimientos"): (
        "CAJERO",
        "SUPERVISOR",
        "CONTADOR",
    ),
    # CAJ-14
    ("GET", "/api/v1/caja/jornadas/{idJornada}/cuadre"): (
        "CAJERO",
        "SUPERVISOR",
        "CONTADOR",
        "ADMIN",
    ),
    # TRX - 01
    ("GET", "/api/v1/transacciones"): (
        "SUPERVISOR",
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    # TRX - 02
    ("GET", "/api/v1/transacciones/{idTransaccion}/comprobante"): PERMISOS[
        "trx-comprobante"
    ],
    ("POST", "/api/v1/transacciones/comprobantes/verificar"): PERMISOS[
        "trx-comprobante"
    ],
    (
        "POST",
        "/api/v1/transacciones/{idTransaccion}/comprobante/envio-simulado",
    ): PERMISOS["trx-comprobante"],
    ("GET", "/api/v1/transacciones/{idTransaccion}"): (
        "SUPERVISOR",
        "AUDITOR",
        "CONTADOR",
        "ADMIN",
    ),
    # CAJ-06
    ("POST", "/api/v1/caja/jornadas/{idJornada}/cancelacion"): ("SUPERVISOR",),
    # CAJ-03
    ("POST", "/api/v1/caja/jornadas"): ("CAJERO",),
    # CAJ - 04
    ("GET", "/api/v1/caja/jornadas/actual"): ("CAJERO",),
    # CAJ - 07
    ("GET", "/api/v1/caja/jornadas/{idJornada}/autorizadores-dotacion"): ("CAJERO",),
    ("GET", "/api/v1/caja/jornadas/{idJornada}/solicitudes-dotacion"): (
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/caja/jornadas/{idJornada}/solicitudes-dotacion"): ("CAJERO",),
    ("POST", "/api/v1/caja/solicitudes-dotacion/{idSolicitud}/confirmacion"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/caja/solicitudes-dotacion/{idSolicitud}/rechazo"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/caja/jornadas/{idJornada}/dotaciones"): (
        "CAJERO",
        "SUPERVISOR",
    ),
    # CAJ - 13
    ("POST", "/api/v1/caja/jornadas/{idJornada}/cuadre"): ("CAJERO",),
    # CAJ - 16
    ("PUT", "/api/v1/caja/jornadas/{idJornada}/cuadre/conteo"): ("CAJERO",),
    # CAJ - 15
    ("POST", "/api/v1/caja/jornadas/{idJornada}/devoluciones"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    ("POST", "/api/v1/caja/jornadas/{idJornada}/solicitudes-devolucion"): ("CAJERO",),
    ("POST", "/api/v1/caja/jornadas/{idJornada}/solicitudes-devolucion/cancelacion"): (
        "CAJERO",
    ),
    ("GET", "/api/v1/caja/jornadas/{idJornada}/solicitudes-devolucion"): (
        "CAJERO",
        "SUPERVISOR",
        "ADMIN",
    ),
    ("GET", "/api/v1/caja/jornadas/{idJornada}/cuadre/conteo/borrador"): ("CAJERO",),
    ("PUT", "/api/v1/caja/jornadas/{idJornada}/cuadre/conteo/borrador"): ("CAJERO",),
    # CAJ-17
    ("POST", "/api/v1/caja/jornadas/{idJornada}/cuadre/autorizacion"): (
        "SUPERVISOR",
        "ADMIN",
    ),
    # CAJ-18
    ("POST", "/api/v1/caja/jornadas/{idJornada}/cierre"): ("CAJERO",),
    # CAJ-09
    ("POST", "/api/v1/caja/jornadas/{idJornada}/depositos"): ("CAJERO",),
    ("POST", "/api/v1/caja/jornadas/{idJornada}/pagos-credito"): ("CAJERO",),
    # CAJ-10
    ("POST", "/api/v1/caja/depositos/{idTransaccion}/series"): ("CAJERO",),
    # CAJ - 11
    ("POST", "/api/v1/caja/jornadas/{idJornada}/retiros"): ("CAJERO",),
    ("POST", "/api/v1/caja/jornadas/{idJornada}/operaciones/prevalidacion"): (
        "CAJERO",
    ),
    # TRX - 03
    ("POST", "/api/v1/transacciones/{idTransaccion}/reverso"): ("CAJERO", "SUPERVISOR"),
    ("GET", "/api/v1/transacciones/motivos-reverso"): ("CAJERO", "SUPERVISOR"),
    # Agencias
    ("POST", "/api/v1/agencias"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/organigrama"): ("ADMIN", "SUPERVISOR", "AUDITOR"),
    ("GET", "/api/v1/organizacion/encargos"): ("ADMIN", "SUPERVISOR", "AUDITOR"),
    ("POST", "/api/v1/organizacion/unidades"): ("ADMIN",),
    ("PUT", "/api/v1/organizacion/unidades/{id_unidad}"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/cargos"): ("ADMIN",),
    ("PUT", "/api/v1/organizacion/cargos/{id_cargo}"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/ocupaciones"): ("ADMIN",),
    ("PATCH", "/api/v1/organizacion/ocupaciones/{id_ocupacion}"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/encargos"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/encargos/{id_encargo}/revocar"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/encargos/avisos"): ROLES,
    ("GET", "/api/v1/organizacion/encargos/mios-vigentes"): ROLES,
    ("GET", "/api/v1/organizacion/gobierno"): ("ADMIN", "SUPERVISOR", "AUDITOR"),
    ("POST", "/api/v1/organizacion/gobierno/organos"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/gobierno/miembros"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/gobierno/miembros/{id_miembro}/registro"): (
        "ADMIN",
    ),
    ("POST", "/api/v1/organizacion/gobierno/miembros/{id_miembro}/cese"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/gobierno/miembros/{id_miembro}/anulacion"): (
        "ADMIN",
    ),
    ("POST", "/api/v1/organizacion/gobierno/miembros/{id_miembro}/dignidades"): (
        "ADMIN",
    ),
    ("POST", "/api/v1/organizacion/gobierno/dignidades/{id_dignidad}/cese"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/gobierno/comites"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("POST", "/api/v1/organizacion/gobierno/comites"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/gobierno/comites/{id_comite}/integrantes"): (
        "ADMIN",
    ),
    ("POST", "/api/v1/organizacion/gobierno/integrantes/{id_integrante}/cese"): (
        "ADMIN",
    ),
    ("POST", "/api/v1/organizacion/gobierno/integrantes/{id_integrante}/anulacion"): (
        "ADMIN",
    ),
    ("GET", "/api/v1/organizacion/gobierno/personal"): ("ADMIN",),
    (
        "GET",
        "/api/v1/organizacion/gobierno/impedimentos",
    ): ("ADMIN",),
    (
        "GET",
        "/api/v1/organizacion/gobierno/{tipo}/{id_persona}/expediente",
    ): ("ADMIN", "AUDITOR"),
    (
        "POST",
        "/api/v1/organizacion/gobierno/{tipo}/{id_persona}/declaraciones",
    ): ("ADMIN",),
    (
        "POST",
        "/api/v1/organizacion/gobierno/{tipo}/{id_persona}/parentescos",
    ): ("ADMIN",),
    (
        "POST",
        "/api/v1/organizacion/gobierno/parentescos/{id_parentesco}/anulacion",
    ): ("ADMIN",),
    (
        "POST",
        "/api/v1/organizacion/gobierno/{tipo}/{id_persona}/documentos",
    ): ("ADMIN",),
    (
        "POST",
        "/api/v1/organizacion/gobierno/documentos/{id_documento}/anulacion",
    ): ("ADMIN",),
    (
        "GET",
        "/api/v1/organizacion/gobierno/documentos/{id_documento}/contenido",
    ): ("ADMIN", "AUDITOR"),
    ("GET", "/api/v1/organizacion/agencias"): ("ADMIN", "SUPERVISOR", "AUDITOR"),
    ("GET", "/api/v1/seguridad/directorio-agencias"): ("ADMIN", "AUDITOR"),
    ("GET", "/api/v1/seguridad/directorio-usuarios"): ("ADMIN", "AUDITOR"),
    ("POST", "/api/v1/seguridad/directorio-usuarios/busqueda"): ("ADMIN", "AUDITOR"),
    ("GET", "/api/v1/seguridad/historial-parametros"): AUTH,
    ("GET", "/api/v1/seguridad/historial-parametros/{clave}"): AUTH,
    ("POST", "/api/v1/organizacion/agencias"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/agencias/{id_agencia}"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("PATCH", "/api/v1/organizacion/agencias/{id_agencia}"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("PUT", "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales"): (
        "ADMIN",
    ),
    ("PATCH", "/api/v1/organizacion/agencias/{id_agencia}/estado"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/agencias/{id_agencia}/restauracion"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/agencias/{id_agencia}/cierre"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("POST", "/api/v1/organizacion/agencias/{id_agencia}/cierre"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/agencias/{id_agencia}/cierre/reasignacion"): (
        "ADMIN",
    ),
    ("GET", "/api/v1/organizacion/actividades-oficina"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("PUT", "/api/v1/organizacion/actividades-oficina/{tipoAgencia}"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/actividades-oficina/transacciones-interbancarias"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("GET", "/api/v1/organizacion/autorizaciones-operacion"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("POST", "/api/v1/organizacion/autorizaciones-operacion"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/entidad/segmentos"): ("ASESOR", "ADMIN"),
    ("POST", "/api/v1/organizacion/entidad/segmentos"): ("ADMIN",),
    ("POST", "/api/v1/organizacion/entidad/operacion-terceros"): ("ADMIN",),
    ("GET", "/api/v1/organizacion/agencias/{id_agencia}/bovedas"): (
        "ADMIN",
        "SUPERVISOR",
        "AUDITOR",
    ),
    ("POST", "/api/v1/organizacion/agencias/{id_agencia}/bovedas"): ("ADMIN",),
    ("PATCH", "/api/v1/organizacion/agencias/{id_agencia}/bovedas/{idBoveda}/estado"): (
        "ADMIN",
    ),
    ("GET", "/api/v1/agencias/{id_agencia}"): ("ADMIN", "SUPERVISOR", "AUDITOR"),
    ("PATCH", "/api/v1/agencias/{id_agencia}"): ("ADMIN",),
    # Productos: consultar exige prd-consultar (todos menos CAJERO en WorkOS); escribir prd-editar
    ("GET", "/api/v1/productos"): CONSULTA_PRODUCTOS,
    ("GET", "/api/v1/productos/subproductos/{id_sub}/numeracion"): CONSULTA_PRODUCTOS,
    # E3-05: cuentas contables de los productos
    ("GET", "/api/v1/contabilidad/cuentas-producto/clases"): CONSULTA_PRODUCTOS,
    (
        "GET",
        "/api/v1/contabilidad/cuentas-producto/tipos/{id_tipo}",
    ): CONSULTA_PRODUCTOS,
    (
        "GET",
        "/api/v1/contabilidad/cuentas-producto/subproductos/{id_sub}",
    ): CONSULTA_PRODUCTOS,
    ("PUT", "/api/v1/contabilidad/cuentas-producto/tipos/{id_tipo}"): (
        ESCRITURA_CONTABLE
    ),
    ("PUT", "/api/v1/productos/subproductos/{id_sub}/numeracion"): ("ADMIN",),
    ("POST", "/api/v1/productos/subproductos/{id_sub}/numeracion/ejemplo"): ("ADMIN",),
    ("GET", "/api/v1/productos/subproductos/{id_sub}/vigencias"): CONSULTA_PRODUCTOS,
    ("GET", "/api/v1/productos/subproductos/{id_sub}/activacion"): CONSULTA_PRODUCTOS,
    ("GET", "/api/v1/productos/{id_producto}/historial"): CONSULTA_PRODUCTOS,
    (
        "GET",
        "/api/v1/productos/subproductos/{id_sub_producto}/historial",
    ): CONSULTA_PRODUCTOS,
    ("POST", "/api/v1/productos/{id_producto}/estado"): ("ADMIN",),
    ("POST", "/api/v1/productos/subproductos/{id_sub_producto}/estado"): ("ADMIN",),
    (
        "GET",
        "/api/v1/productos/subproductos/{id_sub}/regla-calendario",
    ): CONSULTA_PRODUCTOS,
    ("PUT", "/api/v1/productos/subproductos/{id_sub}/regla-calendario"): ("ADMIN",),
    ("GET", "/api/v1/productos/subproductos/{id_sub}/condiciones"): CONSULTA_PRODUCTOS,
    ("POST", "/api/v1/productos/subproductos/{id_sub}/condiciones"): ("ADMIN",),
    ("DELETE", "/api/v1/productos/subproductos/{id_sub}/condiciones/{id_registro}"): (
        "ADMIN",
    ),
    ("PATCH", "/api/v1/productos/subproductos/{id_sub}/condiciones/{id_registro}"): (
        "ADMIN",
    ),
    ("PATCH", "/api/v1/productos/subproductos/{id_sub}/cupos/{id_registro}"): (
        "ADMIN",
    ),
    ("POST", "/api/v1/productos/subproductos/{id_sub}/restricciones"): ("ADMIN",),
    ("DELETE", "/api/v1/productos/subproductos/{id_sub}/restricciones/{id_registro}"): (
        "ADMIN",
    ),
    ("PATCH", "/api/v1/productos/subproductos/{id_sub}/restricciones/{id_registro}"): (
        "ADMIN",
    ),
    (
        "POST",
        "/api/v1/productos/subproductos/{id_sub}/restricciones/{id_registro}/fin",
    ): ("ADMIN",),
    (
        "DELETE",
        "/api/v1/productos/subproductos/{id_sub}/cupos/programaciones/{id_programacion}",
    ): ("ADMIN",),
    ("GET", "/api/v1/productos/{id_producto}"): CONSULTA_PRODUCTOS,
    ("GET", "/api/v1/productos/{id_producto}/campos-adicionales"): CONSULTA_PRODUCTOS,
    ("PUT", "/api/v1/productos/{id_producto}/campos-adicionales"): ("ADMIN",),
    ("POST", "/api/v1/parametros/campos-adicionales/{ambito}"): ("ADMIN",),
    (
        "GET",
        "/api/v1/productos/subproductos/{id_sub_producto}/ficha/imprimible",
    ): CONSULTA_PRODUCTOS,
    ("GET", "/api/v1/productos/grupos"): CONSULTA_PRODUCTOS,
    ("GET", "/api/v1/productos/segmentos-credito"): CONSULTA_PRODUCTOS,
    ("GET", "/api/v1/productos/tipos"): CONSULTA_PRODUCTOS,
    ("DELETE", "/api/v1/productos/{id_producto}"): ("ADMIN",),
    (
        "GET",
        "/api/v1/productos/subproductos/{id_sub_producto}/ficha",
    ): CONSULTA_PRODUCTOS,
    ("POST", "/api/v1/productos"): ("ADMIN",),
    ("PATCH", "/api/v1/productos/{id_producto}"): ("ADMIN",),
    ("POST", "/api/v1/productos/{id_producto}/subproductos"): ("ADMIN",),
    ("PATCH", "/api/v1/productos/subproductos/{id_sub_producto}"): ("ADMIN",),
    (
        "GET",
        "/api/v1/productos/subproductos/{id_sub_producto}/cupos",
    ): CONSULTA_PRODUCTOS,
    ("PUT", "/api/v1/productos/subproductos/{id_sub_producto}/cupos"): ("ADMIN",),
    (
        "GET",
        "/api/v1/productos/subproductos/{id_sub_producto}/vinculos",
    ): CONSULTA_PRODUCTOS,
    ("PUT", "/api/v1/productos/subproductos/{id_sub_producto}/vinculos"): ("ADMIN",),
    ("GET", "/api/v1/productos/{id_producto}/vinculos"): CONSULTA_PRODUCTOS,
    ("PUT", "/api/v1/productos/{id_producto}/vinculos"): ("ADMIN",),
    (
        "GET",
        "/api/v1/productos/subproductos/{id_sub_producto}/restricciones",
    ): CONSULTA_PRODUCTOS,
    ("PUT", "/api/v1/productos/subproductos/{id_sub_producto}/restricciones"): (
        "ADMIN",
    ),
    ("POST", "/api/v1/catalogos/tasas-interes"): ("ADMIN",),
    ("POST", "/api/v1/catalogos/tipos-documento"): ("ADMIN",),
    ("PATCH", "/api/v1/catalogos/tipos-documento/{codigo}"): ("ADMIN",),
    ("GET", "/api/v1/catalogos/administracion"): ("ADMIN", "SUPERVISOR", "ASESOR"),
    ("GET", "/api/v1/catalogos/canales/{id_canal}/horario"): (
        "ADMIN",
        "ASESOR",
        "SUPERVISOR",
    ),
    ("GET", "/api/v1/catalogos/canales/{id_canal}/operaciones"): (
        "ADMIN",
        "ASESOR",
        "SUPERVISOR",
    ),
    ("PUT", "/api/v1/catalogos/canales/{id_canal}/horario/{dia}"): ("ADMIN",),
    ("GET", "/api/v1/catalogos/canales/{id_canal}/productos"): PERMISOS[
        "prd-consultar"
    ],
    ("GET", "/api/v1/catalogos/canales/{id_canal}/campos-adicionales"): (
        "ADMIN",
        "ASESOR",
        "SUPERVISOR",
    ),
    ("PUT", "/api/v1/catalogos/canales/{id_canal}/campos-adicionales"): ("ADMIN",),
    ("GET", "/api/v1/catalogos/ciiu/homologaciones/{actividad}"): (
        "ADMIN",
        "ASESOR",
        "SUPERVISOR",
    ),
    ("POST", "/api/v1/catalogos/ciiu/homologaciones/{actividad}"): ("ADMIN",),
    ("GET", "/api/v1/catalogos/propios"): ("ADMIN", "SUPERVISOR", "ASESOR"),
    ("GET", "/api/v1/catalogos/oficiales"): ("ADMIN", "ASESOR", "SUPERVISOR"),
    ("GET", "/api/v1/catalogos/oficiales/{catalogo}/ediciones"): (
        "ADMIN",
        "ASESOR",
        "SUPERVISOR",
    ),
    ("GET", "/api/v1/catalogos/oficiales/{catalogo}/valores"): (
        "ADMIN",
        "ASESOR",
        "SUPERVISOR",
    ),
    ("POST", "/api/v1/catalogos/propios"): ("ADMIN",),
    ("GET", "/api/v1/catalogos/propios/{id_catalogo}/vigentes"): (
        "ADMIN",
        "SUPERVISOR",
        "ASESOR",
    ),
    ("GET", "/api/v1/catalogos/propios/{id_catalogo}/versiones"): ("ADMIN",),
    ("POST", "/api/v1/catalogos/propios/{id_catalogo}/versiones"): ("ADMIN",),
    ("GET", "/api/v1/catalogos/administracion/{clave}"): (
        "ADMIN",
        "SUPERVISOR",
        "ASESOR",
    ),
    ("PATCH", "/api/v1/catalogos/administracion/{clave}/{id_registro}"): ("ADMIN",),
    ("POST", "/api/v1/catalogos/administracion/{clave}"): ("ADMIN",),
    ("DELETE", "/api/v1/catalogos/administracion/{clave}/{id_registro}"): ("ADMIN",),
    ("POST", "/api/v1/catalogos/administracion/{clave}/confirmacion"): ("ADMIN",),
}


_BASES_CAMPOS_PERSONALES = (
    "/api/v1/productos/{id_producto}/campos-adicionales",
    "/api/v1/catalogos/canales/{id_canal}/campos-adicionales",
    "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales",
)
for base in _BASES_CAMPOS_PERSONALES:
    ruta_personal = base + "/personales"
    lectores = ROLES_POR_RUTA["GET", base]
    ROLES_POR_RUTA.update(
        {
            ("GET", ruta_personal): lectores,
            ("POST", ruta_personal + "/revelacion"): lectores,
            ("POST", ruta_personal + "/revelacion/desafio"): lectores,
            ("PUT", ruta_personal): ROLES_POR_RUTA["PUT", base],
        }
    )


# Cobertura de las rutas aditivas y de los contratos incorporados desde develop.
ROLES_POR_RUTA.update(
    {
        # E10: terminales, gavetas y solicitudes de efectivo del cajero
        # E10-04 (#507): redes de pago. Importar y aplicar: contabilidad; consultar: + AUDITOR
        ("POST", "/api/v1/atm/redes/{idRed}/liquidaciones"): ESCRITURA_CONTABLE,
        (
            "POST",
            "/api/v1/atm/redes/{idRed}/liquidaciones/{idLiquidacion}/aplicar",
        ): ESCRITURA_CONTABLE,
        (
            "GET",
            "/api/v1/atm/redes/{idRed}/liquidaciones/{idLiquidacion}",
        ): LECTURA_CONTABLE,
        ("GET", "/api/v1/atm/redes/partidas"): LECTURA_CONTABLE,
        ("POST", "/api/v1/atm/simulador/pin-block"): PERMISOS["atm-operar"],
        ("GET", "/api/v1/atm/simulador/pan-prueba/{idTarjeta}"): PERMISOS["atm-operar"],
        ("GET", "/api/v1/atm/terminales"): PERMISOS["atm-consultar"],
        ("POST", "/api/v1/atm/terminales"): PERMISOS["atm-administrar"],
        ("GET", "/api/v1/atm/terminales/{idATM}"): PERMISOS["atm-consultar"],
        ("PATCH", "/api/v1/atm/terminales/{idATM}"): PERMISOS["atm-administrar"],
        ("PATCH", "/api/v1/atm/terminales/{idATM}/estado"): PERMISOS["atm-operar"],
        ("GET", "/api/v1/atm/terminales/{idATM}/gavetas"): PERMISOS["atm-consultar"],
        ("GET", "/api/v1/atm/terminales/{idATM}/historial-estados"): PERMISOS[
            "atm-consultar"
        ],
        ("GET", "/api/v1/atm/terminales/{idATM}/transacciones"): PERMISOS[
            "atm-consultar"
        ],
        ("PUT", "/api/v1/atm/terminales/{idATM}/gavetas/{numeroGaveta}"): PERMISOS[
            "atm-administrar"
        ],
        ("POST", "/api/v1/atm/terminales/{idATM}/abastecimientos"): PERMISOS[
            "atm-operar"
        ],
        ("POST", "/api/v1/atm/terminales/{idATM}/descargas"): PERMISOS["atm-operar"],
        ("GET", "/api/v1/atm/solicitudes-efectivo"): PERMISOS["atm-consultar"],
        (
            "POST",
            "/api/v1/atm/solicitudes-efectivo/{idSolicitud}/confirmacion",
        ): PERMISOS["atm-operar"],
        ("POST", "/api/v1/atm/terminales/{idATM}/cuadres"): PERMISOS["atm-operar"],
        ("PATCH", "/api/v1/atm/cuadres/{idCuadreATM}/arqueo"): PERMISOS["atm-operar"],
        ("PATCH", "/api/v1/atm/cuadres/{idCuadreATM}/revision"): PERMISOS["atm-operar"],
        ("PATCH", "/api/v1/atm/cuadres/{idCuadreATM}/cierre"): PERMISOS["atm-operar"],
        ("GET", "/api/v1/atm/cuadres"): PERMISOS["atm-consultar"],
        ("GET", "/api/v1/atm/cuadres/{idCuadreATM}/alerta-integridad"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        ("POST", "/api/v1/atm/cuadres/{idCuadreATM}/reingreso"): PERMISOS["atm-operar"],
        ("POST", "/api/v1/atm/solicitudes-efectivo/{idSolicitud}/rechazo"): PERMISOS[
            "atm-operar"
        ],
        # E8-01: bitácora de auditoría
        ("POST", "/api/v1/auditoria/eventos/busqueda"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        ("POST", "/api/v1/auditoria/eventos/opciones"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        ("POST", "/api/v1/auditoria/usuarios/busqueda"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        ("GET", "/api/v1/auditoria/eventos/{idEvento}"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        ("GET", "/api/v1/auditoria/tipos-evento"): ("ADMIN", "SUPERVISOR", "AUDITOR"),
        ("GET", "/api/v1/auditoria/objetivos/{tipo}/{id}/eventos"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        ("POST", "/api/v1/auditoria/eventos/exportacion"): ("ADMIN", "AUDITOR"),
        ("GET", "/api/v1/auditoria/eventos/exportacion/{idSolicitud}"): (
            "ADMIN",
            "AUDITOR",
        ),
        ("POST", "/api/v1/auditoria/eventos/exportacion/{idSolicitud}/descarga"): (
            "ADMIN",
            "AUDITOR",
        ),
        # E8-02: integridad de la bitácora
        ("POST", "/api/v1/auditoria/verificaciones"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        ("GET", "/api/v1/auditoria/verificaciones"): ("ADMIN", "SUPERVISOR", "AUDITOR"),
        # E8-09: alertas de seguridad
        ("GET", "/api/v1/auditoria/alertas"): ("ADMIN",),
        ("GET", "/api/v1/auditoria/alertas/{idAlerta}"): ("ADMIN",),
        ("POST", "/api/v1/auditoria/alertas/{idAlerta}/revision"): ("ADMIN",),
        ("GET", "/api/v1/auditoria/reglas-alerta"): ("ADMIN",),
        ("PUT", "/api/v1/auditoria/reglas-alerta/{codigo}"): ("ADMIN",),
        # E8-03: motor de reportes (permiso por reporte en Reportes.Definicion)
        ("GET", "/api/v1/reportes"): AUTH,
        ("GET", "/api/v1/reportes/ejecuciones"): AUTH,
        ("POST", "/api/v1/reportes/{codigo}/vista"): AUTH,
        ("POST", "/api/v1/reportes/{codigo}/exportacion"): AUTH,
        # E8-08: monitor de tareas programadas
        ("GET", "/api/v1/sistema/absorciones"): ("ADMIN", "CONTADOR"),
        ("POST", "/api/v1/sistema/absorciones"): ("ADMIN", "CONTADOR"),
        ("GET", "/api/v1/sistema/absorciones/{idAbsorcion}/equivalencias"): (
            "ADMIN",
            "CONTADOR",
        ),
        ("PUT", "/api/v1/sistema/absorciones/{idAbsorcion}/equivalencias"): (
            "ADMIN",
            "CONTADOR",
        ),
        ("PUT", "/api/v1/sistema/absorciones/{idAbsorcion}/anexos/{anexo}"): (
            "ADMIN",
            "CONTADOR",
        ),
        ("POST", "/api/v1/sistema/absorciones/{idAbsorcion}/preparacion"): ("ADMIN",),
        ("POST", "/api/v1/sistema/absorciones/{idAbsorcion}/corte"): (
            "ADMIN",
            "CONTADOR",
        ),
        ("GET", "/api/v1/sistema/absorciones/{idAbsorcion}/simulacion"): (
            "ADMIN",
            "CONTADOR",
        ),
        ("GET", "/api/v1/sistema/lotes"): ("ASESOR", "ADMIN"),
        ("POST", "/api/v1/sistema/lotes"): ("ASESOR", "ADMIN"),
        ("GET", "/api/v1/sistema/lotes/definiciones"): ("ASESOR", "ADMIN"),
        ("POST", "/api/v1/sistema/lotes/definiciones"): ("ADMIN",),
        ("GET", "/api/v1/sistema/lotes/{idLote}"): ("ASESOR", "ADMIN"),
        ("POST", "/api/v1/sistema/lotes/{idLote}/reproceso"): ("ASESOR", "ADMIN"),
        ("GET", "/api/v1/sistema/lotes/programaciones"): ("ADMIN",),
        ("POST", "/api/v1/sistema/lotes/programaciones"): ("ADMIN",),
        ("GET", "/api/v1/sistema/tareas"): ("ADMIN", "AUDITOR"),
        ("GET", "/api/v1/sistema/tareas/{codigo}/ejecuciones"): ("ADMIN", "AUDITOR"),
        ("POST", "/api/v1/sistema/tareas/{codigo}/ejecuciones"): ("ADMIN",),
        ("PATCH", "/api/v1/sistema/tareas/{codigo}/estado"): ("ADMIN",),
        ("PATCH", "/api/v1/sistema/tareas/{codigo}/horario"): ("ADMIN",),
        # NOT-I01: historial de avisos
        ("GET", "/api/v1/notificaciones/envios"): ("ADMIN", "SUPERVISOR", "AUDITOR"),
        ("GET", "/api/v1/notificaciones/envios/{idEnvio}"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        # NOT-I02: plantillas de avisos y preferencias del cliente
        ("GET", "/api/v1/notificaciones/plantillas/catalogo"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        ("GET", "/api/v1/notificaciones/plantillas"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        ("GET", "/api/v1/notificaciones/plantillas/{idPlantilla}"): (
            "ADMIN",
            "SUPERVISOR",
            "AUDITOR",
        ),
        ("POST", "/api/v1/notificaciones/plantillas/vista-previa"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        ("POST", "/api/v1/notificaciones/plantillas/versiones"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        ("PUT", "/api/v1/notificaciones/plantillas/versiones/{idVersion}"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        ("POST", "/api/v1/notificaciones/plantillas/versiones/{idVersion}/descarte"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        ("POST", "/api/v1/notificaciones/plantillas/versiones/{idVersion}/solicitud"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        ("POST", "/api/v1/notificaciones/plantillas/versiones/{idVersion}/adjuntos"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        (
            "DELETE",
            "/api/v1/notificaciones/plantillas/versiones/{idVersion}/adjuntos/{idAdjunto}",
        ): ("ADMIN", "SUPERVISOR"),
        (
            "GET",
            "/api/v1/notificaciones/plantillas/versiones/{idVersion}/adjuntos/{idAdjunto}/contenido",
        ): ("ADMIN", "SUPERVISOR", "AUDITOR"),
        ("GET", "/api/v1/notificaciones/clientes/{idCliente}/preferencias"): (
            "ASESOR",
            "SUPERVISOR",
            "ADMIN",
        ),
        ("PUT", "/api/v1/notificaciones/clientes/{idCliente}/preferencias"): (
            "ASESOR",
            "SUPERVISOR",
            "ADMIN",
        ),
        (
            "POST",
            "/api/v1/notificaciones/clientes/{idCliente}/preferencias/simulacion",
        ): ("ASESOR", "SUPERVISOR", "ADMIN"),
        ("POST", "/api/v1/notificaciones/clientes/{idCliente}/suscripciones"): (
            "ASESOR",
            "SUPERVISOR",
            "ADMIN",
        ),
        # NOT-I04: quien no es ADMIN ni SUPERVISOR recibe solo sus alertas
        ("GET", "/api/v1/notificaciones/alertas-negocio"): AUTH,
        ("GET", "/api/v1/notificaciones/alertas-negocio/{idAlerta}"): AUTH,
        ("GET", "/api/v1/notificaciones/alertas-negocio/pendientes"): AUTH,
        ("GET", "/api/v1/notificaciones/alertas-negocio/responsables"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        # Decide quién es el responsable de esa alerta, no el rol: 403 o 404 en el servicio
        ("POST", "/api/v1/notificaciones/alertas-negocio/{idAlerta}/tomar"): AUTH,
        ("POST", "/api/v1/notificaciones/alertas-negocio/{idAlerta}/atender"): AUTH,
        ("POST", "/api/v1/notificaciones/alertas-negocio/{idAlerta}/reasignar"): AUTH,
        ("GET", "/api/v1/notificaciones/reglas-negocio"): ("ADMIN", "SUPERVISOR"),
        ("PUT", "/api/v1/notificaciones/reglas-negocio/{codigo}"): ("ADMIN",),
        # Seguridad: permisos de roles (WorkOS) y pestañas por rol
        ("GET", "/api/v1/seguridad/permisos"): ("ADMIN",),
        ("PATCH", "/api/v1/seguridad/permisos/{slug}"): ("ADMIN",),
        ("POST", "/api/v1/seguridad/permisos"): ("ADMIN",),
        ("DELETE", "/api/v1/seguridad/permisos/{slug}"): ("ADMIN",),
        ("GET", "/api/v1/seguridad/roles"): ("ADMIN",),
        ("POST", "/api/v1/seguridad/roles/{rol}/permisos"): ("ADMIN",),
        ("DELETE", "/api/v1/seguridad/roles/{rol}/permisos/{permiso}"): ("ADMIN",),
        ("PUT", "/api/v1/seguridad/roles/{rol}/permisos"): ("ADMIN",),
        ("GET", "/api/v1/seguridad/pestanas"): AUTH,
        ("PUT", "/api/v1/seguridad/pestanas"): ("ADMIN",),
        ("GET", "/api/v1/seguridad/pestanas/configuracion"): ("ADMIN",),
        ("PUT", "/api/v1/seguridad/pestanas/configuracion"): ("ADMIN",),
        ("GET", "/api/v1/seguridad/accesos/configuracion"): ("ADMIN",),
        ("PATCH", "/api/v1/seguridad/accesos/configuracion"): ("ADMIN",),
        ("GET", "/api/v1/seguridad/politicas"): ("ADMIN",),
        ("POST", "/api/v1/seguridad/politicas"): ("ADMIN",),
        ("GET", "/api/v1/seguridad/revisiones"): ("ADMIN", "SUPERVISOR"),
        ("POST", "/api/v1/seguridad/revisiones/{identificador}/{decision}"): (
            "ADMIN",
            "SUPERVISOR",
        ),
        ("POST", "/api/v1/seguridad/certificaciones/campanas"): ("ADMIN",),
        ("GET", "/api/v1/seguridad/certificaciones/campanas"): AUTH,
        (
            "GET",
            "/api/v1/seguridad/certificaciones/campanas/{id_campana}/accesos",
        ): AUTH,
        (
            "PUT",
            "/api/v1/seguridad/certificaciones/campanas/{id_campana}/accesos/{id_acceso}/confirmacion",
        ): AUTH,
        (
            "PUT",
            "/api/v1/seguridad/certificaciones/campanas/{id_campana}/accesos/{id_acceso}/retiro",
        ): AUTH,
        ("GET", "/api/v1/auth/agencias"): (),
        ("POST", "/api/v1/auth/agencia-activa"): (),
        ("GET", "/api/v1/usuarios/{idUsuario}/agencias"): ("ADMIN",),
        ("DELETE", "/api/v1/usuarios/{idUsuario}/sesiones"): ("ADMIN",),
        ("GET", "/api/v1/seguridad/sesiones"): ("ADMIN",),
        ("DELETE", "/api/v1/seguridad/sesiones/{huella}"): ("ADMIN",),
        ("DELETE", "/api/v1/seguridad/usuarios/{idUsuario}/sesiones"): ("ADMIN",),
        ("PUT", "/api/v1/usuarios/{idUsuario}/agencias"): ("ADMIN",),
        ("GET", "/api/v1/usuarios/{idUsuario}/agencias/historial"): ("ADMIN",),
        ("PUT", "/api/v1/usuarios/{idUsuario}/agencia"): ("ADMIN",),
        ("GET", "/api/v1/usuarios/{idUsuario}/historial"): ("ADMIN",),
        # Importar el plan de cuentas: con-cuenta-editar (CONTADOR, ADMIN, SUPERVISOR)
        ("GET", "/api/v1/contabilidad/cuentas/importaciones/{id_importacion}"): (
            ESCRITURA_CONTABLE
        ),
        ("POST", "/api/v1/contabilidad/cuentas/importaciones"): ESCRITURA_CONTABLE,
        (
            "POST",
            "/api/v1/contabilidad/cuentas/importaciones/{id_importacion}/aplicar",
        ): ESCRITURA_CONTABLE,
        # Consultar plantillas: los mismos roles que el plan de cuentas; editar, CONTADOR
        ("GET", "/api/v1/contabilidad/plantillas/{id_plantilla}"): LECTURA_CONTABLE,
        ("GET", "/api/v1/contabilidad/plantillas"): LECTURA_CONTABLE,
        ("GET", "/api/v1/contabilidad/reglas-contables"): LECTURA_CONTABLE,
        ("GET", "/api/v1/contabilidad/plantillas/catalogos"): LECTURA_CONTABLE,
        ("GET", "/api/v1/contabilidad/plantillas/{id_plantilla}/solicitudes"): (
            LECTURA_CONTABLE
        ),
        ("GET", "/api/v1/contabilidad/tipos-asiento/{id_tipo}/plantillas"): (
            LECTURA_CONTABLE
        ),
        ("POST", "/api/v1/contabilidad/tipos-asiento/{id_tipo}/plantillas"): (
            EDICION_PLANTILLAS
        ),
        ("POST", "/api/v1/contabilidad/plantillas/{id_plantilla}/solicitudes"): (
            EDICION_PLANTILLAS
        ),
        ("POST", "/api/v1/contabilidad/plantillas/simulaciones"): EDICION_PLANTILLAS,
    }
)


def _rutas_api() -> list[tuple[str, str]]:
    return [
        (metodo.upper(), ruta)
        for ruta, operaciones in app.openapi()["paths"].items()
        if ruta.startswith("/api/")
        for metodo in operaciones
        if metodo in {"get", "post", "put", "patch", "delete"}
    ]


def _concreta(ruta: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: _VALORES_PATH.get(m.group(1), "1"), ruta)


@pytest.fixture(autouse=True)
def _pin_pad_simulado_habilitado(monkeypatch):
    """El CI usa production: simular development para probar permisos del PIN pad,
    sin habilitarlo en produccion real.
    """
    from types import SimpleNamespace

    monkeypatch.setattr(
        tarjetas_pruebas, "get_settings", lambda: SimpleNamespace(app_env="development")
    )


@pytest.fixture
def client():
    # Sin BD real: lo que llegue al repositorio falla, pero el control de acceso ya pasó
    app.dependency_overrides[cooperativa] = lambda: None
    app.dependency_overrides[seguridad] = lambda: None
    app.dependency_overrides[tarjetas_router.seguridad] = lambda: None
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _llamar(client: TestClient, metodo: str, ruta: str):
    if ruta.startswith("/api/v1/seguridad/sesiones"):
        url = _concreta(ruta.replace("{huella}", "a" * 64))
        return client.request(metodo, url, params={"idUsuario": 1})
    if metodo == "POST" and ruta in {
        "/api/v1/usuarios/busqueda",
        "/api/v1/seguridad/directorio-usuarios/busqueda",
    }:
        return client.request(metodo, _concreta(ruta), json={})
    return client.request(metodo, _concreta(ruta))


def _code(respuesta) -> str:
    # Clientes (gestión) y contabilidad aún no usan ProblemDetailsRoute (F-04): ahí
    # FastAPI responde {"detail": {"code": ...}}. Cuando migren, basta con ["code"].
    cuerpo = respuesta.json()
    return cuerpo.get("code") or cuerpo["detail"]["code"]


def test_tabla_de_roles_cubre_todas_las_rutas_protegidas():
    protegidas = (
        set(_rutas_api())
        - _PUBLICAS
        - _TERMINALES
        - _PLATAFORMA
        - {("POST", "/api/v1/auth/refresh")}
    )
    assert protegidas == set(ROLES_POR_RUTA)


def test_pin_block_oculto_exige_sesion(client, eventos_auditados):
    ruta = "/api/v1/pruebas/pin-block"
    assert ruta not in app.openapi()["paths"]

    respuesta = client.post(ruta, json={"idTarjeta": 301, "pin": "7392"})

    assert respuesta.status_code == 401
    assert _code(respuesta) == "NO_AUTENTICADO"
    assert eventos_auditados[-1].accion == "ACCESO_DENEGADO"


@pytest.mark.parametrize("agencia", ["002", None])
@pytest.mark.parametrize(
    "ruta", ["/api/v1/auditoria/tipos-evento", "/api/v1/contabilidad/cuentas-contables"]
)
def test_modulos_centrales_exigen_sesion_en_matriz(client, ruta, agencia):
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_agencia=agencia))

    respuesta = client.get(ruta)

    assert respuesta.status_code == 403
    assert _code(respuesta) == "ACCESO_EXCLUSIVO_MATRIZ"


@pytest.mark.parametrize("ruta", sorted(set(_rutas_api()) - _PUBLICAS - _TERMINALES))
def test_toda_ruta_de_la_api_exige_sesion(client, eventos_auditados, ruta):
    metodo, path = ruta

    r = _llamar(client, metodo, path)

    assert r.status_code == 401
    assert _code(r) == "NO_AUTENTICADO"
    evento = eventos_auditados[-1]
    assert (evento.accion, evento.resultado, evento.usuario) == (
        "ACCESO_DENEGADO",
        "Fallido",
        None,
    )
    assert evento.descripcion.startswith(f"401 {metodo} {path} trace=")


def test_atm_registrado_exige_credencial_aun_con_sesion_workos(
    client, eventos_auditados
):
    simular_sesion(app, USUARIO)
    respuesta = client.post("https://testserver/api/v1/atm/auth")
    assert respuesta.status_code == 401
    assert _code(respuesta) == "TERMINAL_NO_AUTORIZADO"
    assert eventos_auditados[-1].accion == "ACCESO_DENEGADO"
    assert "/api/v1/atm/auth" in app.openapi()["paths"]


def test_reglas_contables_rechaza_encabezado_de_laboratorio_sin_sesion(client):
    respuesta = client.get(
        "https://testserver/api/v1/contabilidad/reglas-contables",
        headers={"X-Lab-Actor": "contador"},
    )
    assert respuesta.status_code == 401
    assert _code(respuesta) == "NO_AUTENTICADO"


def test_logout_exige_jwt_atm_aun_con_sesion_workos(client):
    simular_sesion(app, USUARIO)
    respuesta = client.post("https://testserver/api/v1/atm/logout")
    assert respuesta.status_code == 401
    assert _code(respuesta) == "SESION_ATM_INVALIDA"
    assert (
        app.openapi()["paths"]["/api/v1/atm/logout"]["post"]["operationId"] == "ATM09"
    )


@pytest.mark.parametrize("sesion_workos", [False, True])
@pytest.mark.parametrize("authorization", [None, "Bearer no-es-un-jwt"])
@pytest.mark.parametrize(
    "ruta_atm",
    ["consulta-saldo", "cambio-pin", "transferencias", "reversos", "retiros"],
)
def test_consulta_saldo_exige_sesion_atm_valida(
    client, monkeypatch, sesion_workos, authorization, ruta_atm
):
    from unittest.mock import Mock

    from cryptography.hazmat.primitives.asymmetric import rsa

    from app.modules.atm import router as atm_router
    from app.modules.atm import session as atm_session

    if sesion_workos:
        simular_sesion(app, USUARIO)
    emisor = atm_session.EmisorSesionATM(
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
        "atm-laboratorio",
        "atm-laboratorio",
    )
    monkeypatch.setattr(atm_session, "preparar_emisor_atm", lambda: emisor)
    base_de_datos = Mock(side_effect=AssertionError("No debe acceder a SQL"))
    monkeypatch.setattr(atm_router, "get_engine", base_de_datos)
    monkeypatch.setattr(atm_session, "get_engine", base_de_datos)
    respuesta = client.post(
        "https://testserver/api/v1/atm/" + ruta_atm,
        headers={} if authorization is None else {"Authorization": authorization},
        json={"idCuenta": 1, "registroUnico": "SALDOLAB0001"},
    )
    assert respuesta.status_code == 401
    assert _code(respuesta) == "SESION_ATM_INVALIDA"
    assert respuesta.headers["WWW-Authenticate"] == "Bearer"
    base_de_datos.assert_not_called()


@pytest.mark.parametrize(
    ("ruta", "roles"),
    [(r, roles) for r, roles in ROLES_POR_RUTA.items() if roles],
    ids=lambda v: " ".join(v) if isinstance(v, tuple) else v,
)
def test_rol_fuera_de_la_tarea_recibe_403(client, ruta, roles):
    simular_sesion(app, usuario_con_roles(*(r for r in ROLES if r not in roles)))

    r = _llamar(client, *ruta)

    assert r.status_code == 403
    assert _code(r) == "SIN_PERMISO"


def test_motivos_de_reverso_exigen_permiso_de_ejecucion(client):
    simular_sesion(app, replace(usuario_con_roles("CAJERO"), permisos=()))
    respuesta = _llamar(client, "GET", "/api/v1/transacciones/motivos-reverso")
    assert respuesta.status_code == 403
    assert _code(respuesta) == "SIN_PERMISO"


# Escriben un catálogo común: además del rol, administrador de plataforma
_ESCRIBEN_COMUNES = {
    ("POST", "/api/v1/catalogos/tipos-documento"),
    ("PATCH", "/api/v1/catalogos/tipos-documento/{codigo}"),
    ("PATCH", "/api/v1/contabilidad/tipos-asiento/{idTipoAsiento}"),
}


@pytest.mark.parametrize("ruta", list(ROLES_POR_RUTA), ids=" ".join)
def test_roles_de_la_tarea_pasan_el_control(client, ruta, monkeypatch):
    roles = ROLES_POR_RUTA[ruta]
    usuario = usuario_con_roles(*roles)
    if ruta[1].startswith("/api/v1/auditoria/eventos/exportacion"):
        usuario = replace(usuario, permisos=(*usuario.permisos, "org-exportar"))
    if ruta[1].startswith("/api/v1/cuentas/{idCuenta}/revelacion"):
        usuario = replace(usuario, permisos=("cuentas-ver-numero",))
    if ruta == ("GET", "/api/v1/transacciones/motivos-reverso"):
        from app.core.database.entidad import Entidad
        from app.modules.catalogos import motivos_reverso

        usuario = replace(usuario, permisos=("trx-reversar",))
        monkeypatch.setattr(motivos_reverso, "actual", lambda: Entidad(41))
    if ruta[1] in {
        "/api/v1/catalogos/canales/{id_canal}/horario",
        "/api/v1/catalogos/canales/{id_canal}/operaciones",
        "/api/v1/catalogos/canales/{id_canal}/horario/{dia}",
        "/api/v1/catalogos/canales/{id_canal}/productos",
    }:
        from app.core.database.entidad import Entidad
        from app.modules.catalogos import horario_canal

        monkeypatch.setattr(horario_canal, "actual", lambda: Entidad(41))
    if ruta[1].startswith("/api/v1/clientes/{idCliente}/consultas-externas"):
        from types import SimpleNamespace

        from app.core.database.entidad import Entidad
        from app.modules.clientes import consultas_externas
        from app.modules.parametros import campos_adicionales

        monkeypatch.setattr(campos_adicionales, "actual", lambda: Entidad(41))
        monkeypatch.setattr(
            consultas_externas,
            "get_settings",
            lambda: SimpleNamespace(app_env="development"),
        )
    if ruta[1] in {
        "/api/v1/productos/{id_producto}/campos-adicionales",
        "/api/v1/creditos/garantes/{idGarante}/bienes",
        "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales",
        "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales/personales",
        "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales/personales/revelacion",
        "/api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales/personales/revelacion/desafio",
        "/api/v1/clientes/{idCliente}/campos-adicionales",
        "/api/v1/clientes/{idCliente}/campos-adicionales/personales",
        "/api/v1/clientes/{idCliente}/campos-adicionales/personales/revelacion",
        "/api/v1/clientes/{idCliente}/campos-adicionales/personales/revelacion/desafio",
        "/api/v1/catalogos/canales/{id_canal}/campos-adicionales",
        "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales",
    } or any(
        ruta[1].startswith(base + "/personales") for base in _BASES_CAMPOS_PERSONALES
    ):
        from app.core.database.entidad import Entidad
        from app.modules.parametros import campos_adicionales

        monkeypatch.setattr(campos_adicionales, "actual", lambda: Entidad(41))
    if ruta[1] == "/api/v1/catalogos/ciiu/homologaciones/{actividad}":
        from app.core.database.entidad import Entidad
        from app.modules.catalogos import homologacion_ciiu

        monkeypatch.setattr(homologacion_ciiu, "actual", lambda: Entidad(41))
    if ruta[1].startswith("/api/v1/catalogos/propios"):
        from app.core.database.entidad import Entidad
        from app.modules.catalogos import propios

        monkeypatch.setattr(propios, "actual", lambda: Entidad(41))
    if ruta == ("GET", "/api/v1/usuarios/{idUsuario}/excepcion-mfa"):
        from app.modules.aprobaciones import identidad

        usuario = replace(
            usuario, id_organizacion="org_prueba", permisos=("seg:mfa:aprobar",)
        )
        monkeypatch.setattr(
            identidad,
            "vigente",
            lambda sujeto, org: identidad.Actor(
                sujeto, org, None, 1, ("ADMIN",), frozenset({"seg:mfa:aprobar"}), ()
            ),
        )
    if ruta[1].endswith("/directorio/sincronizar"):
        from app.core.tareas.ejecutor import Conteo
        from app.modules.aprobaciones import identidad

        usuario = replace(
            usuario,
            id_organizacion="org_prueba",
            permisos=(*usuario.permisos, "seg:directorio:sincronizar"),
        )
        monkeypatch.setattr(
            identidad,
            "vigente",
            lambda sujeto, org: identidad.Actor(
                sujeto,
                org,
                None,
                1,
                ("ADMIN",),
                frozenset({"seg:directorio:sincronizar"}),
                (),
            ),
        )
        monkeypatch.setattr("app.modules.auth.directorio.sincronizar", Conteo)
    if ruta == ("POST", "/api/v1/sistema/absorciones/{idAbsorcion}/corte"):
        from app.modules.aprobaciones import identidad

        usuario = replace(
            usuario,
            id_organizacion="org_prueba",
            id_agencia="001",
            id_agencias=("001",),
        )
        monkeypatch.setattr(
            identidad,
            "vigente",
            lambda sujeto, org: identidad.Actor(
                sujeto, org, "001", 1, ("ADMIN", "CONTADOR"), frozenset(), ("001",)
            ),
        )
    if ruta in _ESCRIBEN_COMUNES:
        monkeypatch.setattr(plataforma, "_consultar", lambda _id: True)
    if "/sesiones" in ruta[1]:
        usuario = replace(
            usuario,
            id_organizacion="org_fixture_autorizacion",
            permisos=(*usuario.permisos, "seg-sesion-cerrar"),
        )
    if ruta == ("POST", "/api/v1/cuentas/{idCuenta}/retenciones/{idRet}/ejecucion"):
        usuario = replace(usuario, permisos=(*usuario.permisos, "ret-ejecutar"))
    if ruta[1] == "/api/v1/creditos/{idCredito}/certificado-cancelacion":
        usuario = replace(usuario, id_agencia="001", id_agencias=("001",), id_interno=3)
    if ruta[1] == "/api/v1/transacciones/{idTransaccion}/comprobante/envio-simulado":
        from app.core.database.entidad import Entidad
        from app.modules.parametros import campos_adicionales

        usuario = replace(usuario, id_agencia="001", id_agencias=("001",), id_interno=3)
        monkeypatch.setattr(campos_adicionales, "actual", lambda: Entidad(41))
    if "/refinanciaciones" in ruta[1]:
        permiso = "cre-refinanciar" if not roles else "cre-solicitar:aprobar"
        usuario = replace(usuario, permisos=(*usuario.permisos, permiso))
    if ruta == ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/resolucion"):
        usuario = replace(
            usuario, permisos=(*usuario.permisos, "cre-solicitar:aprobar")
        )
    if ruta in {
        ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/desembolso"),
        ("GET", "/api/v1/creditos/solicitudes/{idSolicitud}/desembolso"),
        ("GET", "/api/v1/creditos/solicitudes/desembolsos/pendientes"),
        ("POST", "/api/v1/creditos/solicitudes/{idSolicitud}/desembolso/reverso"),
    }:
        usuario = replace(usuario, permisos=(*usuario.permisos, "cre-desembolsar"))
    if ruta[1].endswith(("/validacion", "/debito-automatico")):
        usuario = replace(
            usuario, permisos=(*usuario.permisos, "cre-documento:validar")
        )

    if any(
        segmento in ruta[1]
        for segmento in (
            "/firmas",
            "/requisitos-desembolso",
            "/evidencias-desembolso",
            "/instrumentos-demo",
        )
    ):
        usuario = replace(usuario, permisos=(*usuario.permisos, "cre-documento"))

    if (
        ruta[1].startswith(
            (
                "/api/v1/aprobaciones",
                "/api/v1/caja/solicitudes/",
                "/api/v1/productos",
                "/api/v1/contabilidad/cuentas-producto",
                "/api/v1/seguridad/historial-parametros",
                "/api/v1/auditoria/reglas-alerta/",
                "/api/v1/notificaciones/reglas-negocio/",
            )
        )
        or ruta[1]
        in {
            "/api/v1/parametros",
            "/api/v1/parametros/{clave}",
            "/api/v1/parametros/{clave}/valores",
            "/api/v1/parametros/{clave}/valores/{id_valor}",
            "/api/v1/parametros/series-indices/{codigo}/valores",
            "/api/v1/caja/cajas-fisicas/{idCajaFisica}/limite-efectivo",
            "/api/v1/caja/cajas-fisicas/{idCajaFisica}/estado",
        }
        or ruta == ("POST", "/api/v1/caja/cajas-fisicas")
        or "/retenciones" in ruta[1]
        or ruta[1] == "/api/v1/cuentas/{idCuenta}/subproducto"
        or ruta == ("POST", "/api/v1/cuentas/{idCuenta}/cierre")
        or ruta == ("POST", "/api/v1/cuentas/{idCuenta}/cierre/liquidacion-intereses")
        or ruta == ("POST", "/api/v1/cuentas/{idCuenta}/liquidacion-aportes")
        or ruta == ("POST", "/api/v1/tarjetas")
        or (ruta[0] == "PUT" and ruta[1].startswith("/api/v1/creditos/"))
        or ruta[1].startswith("/api/v1/creditos/solicitudes/{idSolicitud}/desembolso")
        or ruta[1].endswith("/evidencias-desembolso/{tipo}/validacion")
    ):
        from app.modules.aprobaciones import identidad

        # Esta matriz comprueba el guarda comun. La revalidacion WorkOS y el
        # permiso por operacion se prueban en las suites especificas de E0-08.
        usuario = replace(usuario, id_organizacion="org_fixture_autorizacion")
        monkeypatch.setattr(
            identidad, "get_organizacion_id", lambda: usuario.id_organizacion
        )
    if ruta == ("POST", "/api/v1/caja/cajas-fisicas") or ruta[1] in {
        "/api/v1/creditos/{idCredito}/refinanciaciones/{idRevision}/aplicacion",
        "/api/v1/creditos/{idCredito}/refinanciaciones/{idRevision}/decision",
        "/api/v1/contabilidad/plantillas/{id_plantilla}/solicitudes",
        "/api/v1/contabilidad/cortes-e201",
        "/api/v1/contabilidad/cortes-e201/contexto",
        "/api/v1/contabilidad/cortes-e201/{id_plan}",
        "/api/v1/organizacion/agencias/{id_agencia}/bovedas",
        "/api/v1/organizacion/agencias/{id_agencia}/bovedas/{idBoveda}/estado",
        "/api/v1/organizacion/agencias/{id_agencia}/cierre",
        "/api/v1/organizacion/agencias/{id_agencia}/cierre/reasignacion",
        "/api/v1/organizacion/actividades-oficina/{tipoAgencia}",
        "/api/v1/creditos/solicitudes/{idSolicitud}/resolucion",
        "/api/v1/creditos/solicitudes/{idSolicitud}/desembolso",
        "/api/v1/creditos/solicitudes/desembolsos/pendientes",
        "/api/v1/creditos/solicitudes/{idSolicitud}/desembolso/reverso",
        "/api/v1/creditos/solicitudes/{idSolicitud}/planes/{version}/evidencias-desembolso/{tipo}/validacion",
        # E4-04: el envío y el reverso resuelven la identidad de E0-08 (WorkOS)
        "/api/v1/contabilidad/asientos/{idAsiento}/envio",
        "/api/v1/contabilidad/asientos/{idAsiento}/reverso",
        # E10: abastecimiento/descarga y su confirmación resuelven la identidad (WorkOS)
        "/api/v1/atm/terminales/{idATM}/abastecimientos",
        "/api/v1/atm/terminales/{idATM}/descargas",
        "/api/v1/atm/solicitudes-efectivo/{idSolicitud}/confirmacion",
        "/api/v1/atm/solicitudes-efectivo/{idSolicitud}/rechazo",
        "/api/v1/atm/terminales/{idATM}/cuadres",
        "/api/v1/atm/cuadres/{idCuadreATM}/arqueo",
        # E10-04: aplicar una liquidación de red solicita aprobación (identidad WorkOS)
        "/api/v1/atm/redes/{idRed}/liquidaciones/{idLiquidacion}/aplicar",
        # PAR-I06: el alta de un encargo es una solicitud de E0-08
        "/api/v1/organizacion/encargos",
        # NOT-I02: enviar una plantilla a aprobar
        "/api/v1/notificaciones/plantillas/versiones/{idVersion}/solicitud",
        "/api/v1/atm/cuadres/{idCuadreATM}/revision",
        "/api/v1/atm/cuadres/{idCuadreATM}/cierre",
        "/api/v1/atm/cuadres/{idCuadreATM}/reingreso",
    }:
        from app.core.api.errors import problema
        from app.modules.aprobaciones import identidad

        usuario = replace(usuario, id_organizacion="org_fixture_autorizacion")

        def sin_proveedor(*args):
            raise problema(503, "IDENTIDAD_NO_DISPONIBLE", "Fixture de autorizacion.")

        monkeypatch.setattr(identidad, "vigente", sin_proveedor)
    simular_sesion(app, usuario)

    r = _llamar(client, *ruta)

    # D-01: estos endpoints requieren vinculación
    # WorkOS -> IdUsuario interno.
    rutas_con_vinculacion = {
        ("GET", "/api/v1/caja/jornadas/actual"),
        ("POST", "/api/v1/caja/jornadas/{idJornada}/cierre"),
        ("POST", "/api/v1/caja/jornadas/{idJornada}/depositos"),
        ("POST", "/api/v1/caja/depositos/{idTransaccion}/series"),
        ("POST", "/api/v1/caja/jornadas/{idJornada}/retiros"),
        ("POST", "/api/v1/caja/jornadas/{idJornada}/operaciones/prevalidacion"),
        ("POST", "/api/v1/transacciones/{idTransaccion}/reverso"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/firmantes"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/firmantes/{idRelacion}/fin"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/personales"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/representacion"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/personales/{idRelacion}/fin"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/tutor"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/tutor/relevo"),
        ("PUT", "/api/v1/clientes/{idCliente}/contacto-tutor"),
        ("POST", "/api/v1/cuentas/{idCuenta}/cierre"),
        ("POST", "/api/v1/cuentas/{idCuenta}/cierre/liquidacion-intereses"),
    }

    if ruta in rutas_con_vinculacion and r.status_code == 403:
        assert r.json().get("code") == "USUARIO_INTERNO_NO_VINCULADO"
        return

    assert r.status_code not in {401, 403}


@pytest.mark.parametrize(
    "ruta",
    [r for r in ROLES_POR_RUTA if r[1].startswith("/api/v1/boveda/")],
    ids=" ".join,
)
def test_admin_respeta_roles_de_las_rutas_de_boveda(client, ruta):
    simular_sesion(app, usuario_con_roles("ADMIN"))

    respuesta = _llamar(client, *ruta)

    if "ADMIN" in ROLES_POR_RUTA[ruta]:
        assert respuesta.status_code not in {401, 403}
    else:
        assert respuesta.status_code == 403
        assert _code(respuesta) == "SIN_PERMISO"


def test_require_auth_entrega_el_usuario_de_la_sesion():
    from starlette.requests import Request

    assert (
        require_auth(
            Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/v1/auth/me",
                    "headers": [],
                }
            ),
            USUARIO,
        )
        is USUARIO
    )


def test_403_auditado_con_el_usuario_vinculado(client, eventos_auditados, monkeypatch):

    usuario = replace(usuario_con_roles("CAJERO"), id_interno=12)
    # La sesión real deja el usuario en request.state; aquí se simula ese paso

    def sesion(request: Request) -> Usuario:
        request.state.usuario = usuario
        return usuario

    from app.core.security.auth import usuario_actual

    app.dependency_overrides[usuario_actual] = sesion

    r = client.get("/api/v1/tarjetas/1/historial?fechaDesde=2026-01-01")

    assert r.status_code == 403
    assert sorted(e.accion for e in eventos_auditados) == [
        "ACCESO_DENEGADO",
        "TAR_CONSULTADO",
    ]
    for evento in eventos_auditados:
        assert evento.usuario == 12
        assert evento.resultado == "Fallido"
        # Sin query string ni identificador externo redundante.
        assert "fechaDesde" not in evento.descripcion
        assert "usuario=" not in evento.descripcion


def test_403_de_usuario_sin_vinculo_registra_su_id_de_workos(client, eventos_auditados):
    usuario = replace(usuario_con_roles("CAJERO"), id_interno=None)

    def sesion(request: Request) -> Usuario:
        request.state.usuario = usuario
        return usuario

    from app.core.security.auth import usuario_actual

    app.dependency_overrides[usuario_actual] = sesion

    client.get("/api/v1/tarjetas/1")

    evento = eventos_auditados[-1]
    assert evento.usuario is None
    assert evento.descripcion.endswith(f"usuario={usuario.id_usuario}")
    # Los roles de WorkOS con que se negó quedan en la auditoría
    assert evento.roles == "CAJERO"


def test_respuestas_que_no_son_401_ni_403_no_se_auditan(client, eventos_auditados):
    simular_sesion(app)

    client.get("/api/v1/clientes", params={"page": "0"})

    assert eventos_auditados == []


def test_smoke_test_sigue_siendo_publico(client, eventos_auditados, monkeypatch):
    from app import smoke_test

    monkeypatch.setattr(smoke_test, "_db_ok", lambda _db: True)

    r = client.get("/smoke-test")

    assert r.status_code == 200
    assert eventos_auditados == []


def test_b26_el_cajero_cobra_creditos_en_efectivo_con_cre_pago_y_caj_deposito():
    """B26: la asignación de caj-deposito a CAJERO hace usable CAJPagoCuotaCredito sin
    retirar cre-pago; ningún otro rol lo recibe."""
    from app.core.security.permisos import PERMISOS, permisos_de

    assert PERMISOS["caj-deposito"] == ("CAJERO",)
    assert {"caj-deposito", "cre-pago"} <= set(permisos_de(("CAJERO",)))
    for rol in ("ADMIN", "SUPERVISOR", "ASESOR", "CONTADOR", "AUDITOR"):
        assert "caj-deposito" not in permisos_de((rol,))
