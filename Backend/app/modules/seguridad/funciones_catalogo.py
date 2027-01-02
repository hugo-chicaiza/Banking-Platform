"""Catálogo revisable por operación; los valores iniciales no limitan la delegación."""

import re
from dataclasses import dataclass

from app.core.security.auth import ROLES
from app.core.security.permisos import PERMISOS

ATENCION = ("ADMIN", "ASESOR", "CAJERO", "SUPERVISOR")
GESTORES = ("ADMIN", "ASESOR", "SUPERVISOR")
REGISTRO = ("ADMIN", "ASESOR")
AUDITORIA = ("ADMIN", "SUPERVISOR", "AUDITOR")
CONTABLES = ("ADMIN", "CONTADOR", "AUDITOR")
# El plan de cuentas lo lee también el SUPERVISOR: elige cuentas al asignarlas a los
# productos y en las plantillas
PLAN_CUENTAS = (*CONTABLES, "SUPERVISOR")
# Los asientos también: el SUPERVISOR registra asientos manuales (E4-04)
ASIENTOS = (*CONTABLES, "SUPERVISOR")
APROBAR_SOLICITUD_TARJETA = "tarjetas.aprobarSolicitud"
APROBAR_DESBLOQUEO_TARJETA = "tarjetas.aprobarDesbloqueo"
FUNCIONES_TARJETA_OPERATIVAS = frozenset(
    {
        "tarjetas.emitir",
        "tarjetas.cambiarEstado",
        "tarjetas.asignarPin",
        "tarjetas.verSobrePin",
    }
)


@dataclass(frozen=True)
class Funcion:
    id: str
    nombre: str
    modulo: str
    roles_iniciales: tuple[str, ...]
    operaciones: tuple[tuple[str, str], ...]
    rutas: tuple[str, ...] = ()
    dependencias: tuple[str, ...] = ()
    delegable: bool = True


def _f(
    id_: str,
    nombre: str,
    modulo: str,
    roles: tuple[str, ...],
    operaciones: tuple[tuple[str, str], ...],
    ruta: str,
    dependencias: tuple[str, ...] = (),
    *,
    delegable: bool = True,
) -> Funcion:
    return Funcion(
        id_, nombre, modulo, roles, operaciones, (ruta,), dependencias, delegable
    )


C = "/api/v1/clientes"
Q = "/api/v1/cuentas"
T = "/api/v1/tarjetas"


def _lecturas_personales(ruta: str) -> tuple[tuple[str, str], ...]:
    return (
        ("GET", ruta),
        ("POST", ruta + "/revelacion/desafio"),
        ("POST", ruta + "/revelacion"),
    )


_CAMPOS_OFICINA = (
    "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales/personales"
)
P = "/api/v1/productos"
G = "/api/v1/catalogos"
_CAMPOS_PRODUCTO = P + "/{id_producto}/campos-adicionales/personales"
_CAMPOS_CANAL = G + "/canales/{id_canal}/campos-adicionales/personales"
B = "/api/v1/contabilidad"
U = "/api/v1/usuarios"

# E1-10 conserva su autorización operativa y su cola de aprobación propias.
# Incluir una sección aquí no concede funciones ni sustituye sus verificaciones.
SECCIONES_LEGADAS = frozenset({"parametros.consultar"})

FUNCIONES = (
    _f(
        "clientes.registrar",
        "Registrar cliente",
        "Clientes",
        REGISTRO,
        (
            ("GET", C + "/registro/requisitos"),
            ("GET", C + "/registro/tutores/{idTutor}/correo"),
            ("POST", C + "/validaciones/documento"),
            ("POST", C + "/validaciones/parecidos"),
            ("POST", C),
            ("POST", C + "/reincorporaciones"),
        ),
        "/registrar-cliente",
    ),
    _f(
        "clientes.consultar",
        "Consultar clientes",
        "Clientes",
        ATENCION,
        (
            ("POST", C + "/busqueda"),
            ("GET", C + "/{idCliente}"),
            ("GET", C + "/{idCliente}/campos-adicionales"),
            ("GET", C + "/{idCliente}/consultas-externas"),
            ("GET", C + "/{idCliente}/documentos"),
            ("GET", C + "/{idCliente}/relaciones/firmantes"),
            ("GET", C + "/{idCliente}/relaciones/personales"),
            ("GET", C + "/{idCliente}/relaciones/tutor"),
            ("GET", C + "/{idCliente}/relaciones/representacion"),
            ("GET", C + "/{idCliente}/contacto-tutor"),
        ),
        "/clientes-busqueda",
    ),
    _f(
        "clientes.verSensible",
        "Ver datos completos del cliente (con MFA)",
        "Clientes",
        GESTORES,
        (
            ("POST", C + "/{idCliente}/revelacion/desafio"),
            ("POST", C + "/{idCliente}/revelacion"),
            ("GET", C + "/{idCliente}/campos-adicionales/personales"),
            (
                "POST",
                C + "/{idCliente}/campos-adicionales/personales/revelacion/desafio",
            ),
            ("POST", C + "/{idCliente}/campos-adicionales/personales/revelacion"),
        ),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.exportar",
        "Exportar listado de clientes",
        "Clientes",
        ("ADMIN", "SUPERVISOR"),
        (("POST", C + "/busqueda/exportacion"),),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.editar",
        "Editar cliente",
        "Clientes",
        REGISTRO,
        (
            ("PATCH", C + "/{idCliente}"),
            ("PUT", C + "/{idCliente}/campos-adicionales"),
            ("PUT", C + "/{idCliente}/campos-adicionales/personales"),
            ("POST", C + "/{idCliente}/consultas-externas"),
            ("POST", C + "/{idCliente}/consultas-externas/consentimientos"),
            (
                "DELETE",
                C
                + "/{idCliente}/consultas-externas/consentimientos/{idConsentimiento}",
            ),
            ("POST", C + "/{idCliente}/documentos"),
            ("PATCH", C + "/{idCliente}/documentos/{idDocumento}"),
            ("PUT", C + "/{idCliente}/documentos/{idDocumento}/principal"),
            ("POST", C + "/{idCliente}/relaciones/firmantes"),
            ("POST", C + "/{idCliente}/relaciones/firmantes/{idRelacion}/fin"),
            ("POST", C + "/{idCliente}/relaciones/personales"),
            ("POST", C + "/{idCliente}/relaciones/personales/{idRelacion}/fin"),
            ("POST", C + "/{idCliente}/relaciones/tutor"),
            ("POST", C + "/{idCliente}/relaciones/tutor/relevo"),
            ("POST", C + "/{idCliente}/relaciones/representacion"),
            ("GET", C + "/{idCliente}/relaciones/tutor/candidatos/{idTutor}/correo"),
            ("GET", C + "/{idCliente}/contacto-tutor/revision"),
            ("PUT", C + "/{idCliente}/contacto-tutor"),
        ),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.cambiarEstado",
        "Cambiar estado del cliente",
        "Clientes",
        GESTORES,
        (("PATCH", C + "/{idCliente}/estado"),),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.unir",
        "Unir fichas repetidas",
        "Clientes",
        GESTORES,
        (
            ("GET", C + "/{idCliente}/fusion/{idPrincipal}"),
            ("POST", C + "/{idCliente}/fusion"),
        ),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.pedirExcepcion",
        "Consultar requisitos por producto y pedir excepciones",
        "Clientes",
        GESTORES,
        (
            ("GET", C + "/{idCliente}/requisitos-producto/{idSubProducto}"),
            ("POST", C + "/{idCliente}/excepciones-requisito"),
        ),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.verHistorial",
        "Ver historial del cliente",
        "Clientes",
        AUDITORIA,
        (("GET", C + "/{idCliente}/historial"),),
        "/clientes-busqueda",
    ),
    _f(
        "clientes.verPerfil",
        "Ver perfil del cliente",
        "Clientes",
        GESTORES,
        (("GET", C + "/{idCliente}/perfil"),),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.archivos.consultar",
        "Consultar archivos del cliente",
        "Clientes",
        PERMISOS["cli-archivo-ver"],
        (
            ("GET", C + "/{idCliente}/archivos"),
            ("GET", C + "/{idCliente}/archivos/{idArchivo}/contenido"),
        ),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.archivos.gestionar",
        "Subir o reemplazar archivos del cliente",
        "Clientes",
        PERMISOS["cli-archivo"],
        (
            ("POST", C + "/{idCliente}/archivos"),
            ("GET", C + "/{idCliente}/archivos/clases"),
        ),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.archivos.alta",
        "Adjuntar documentos al alta de clientes",
        "Clientes",
        REGISTRO,
        (
            ("POST", C + "/alta-temporal"),
            ("GET", C + "/alta-temporal/clases"),
            ("POST", C + "/alta-temporal/{tramite}/archivos"),
            ("POST", C + "/alta-temporal/{tramite}/confirmacion"),
        ),
        "/registrar-cliente",
        ("clientes.registrar", "clientes.archivos.gestionar"),
    ),
    _f(
        "clientes.direcciones.consultar",
        "Consultar direcciones",
        "Clientes",
        REGISTRO,
        (("GET", C + "/{idCliente}/direcciones"),),
        "/clientes-busqueda",
    ),
    _f(
        "clientes.direcciones.gestionar",
        "Gestionar direcciones",
        "Clientes",
        REGISTRO,
        (
            ("POST", C + "/{idCliente}/direcciones"),
            ("PATCH", C + "/{idCliente}/direcciones/{idDireccion}"),
            ("DELETE", C + "/{idCliente}/direcciones/{idDireccion}"),
        ),
        "/clientes-busqueda",
        (
            "clientes.direcciones.consultar",
            "clientes.consultar",
        ),
    ),
    _f(
        "clientes.correos.consultar",
        "Consultar correos secundarios",
        "Clientes",
        ATENCION,
        (("GET", C + "/{idCliente}/emails"),),
        "/clientes-busqueda",
        ("clientes.consultar",),
    ),
    _f(
        "clientes.correos.gestionar",
        "Gestionar y verificar correos",
        "Clientes",
        REGISTRO,
        (
            ("POST", C + "/{idCliente}/emails"),
            ("DELETE", C + "/{idCliente}/emails/{idEmail}"),
            ("POST", C + "/{idCliente}/email/verificacion"),
            ("POST", C + "/{idCliente}/emails/{idEmail}/verificacion"),
        ),
        "/clientes-busqueda",
        ("clientes.correos.consultar", "clientes.consultar"),
    ),
    _f(
        "clientes.riesgo.consultar",
        "Consultar evaluaciones de riesgo",
        "Clientes",
        AUDITORIA + ("ASESOR",),
        (
            ("GET", C + "/{idCliente}/evaluaciones-riesgo"),
            ("GET", C + "/{idCliente}/habilitacion"),
        ),
        "/clientes-busqueda",
    ),
    _f(
        "clientes.riesgo.evaluar",
        "Evaluar riesgo del cliente",
        "Clientes",
        GESTORES,
        (
            ("POST", C + "/{idCliente}/evaluaciones-riesgo"),
            ("GET", C + "/{idCliente}/evaluaciones-riesgo/estado"),
            ("POST", C + "/{idCliente}/evaluaciones-riesgo/reevaluaciones"),
        ),
        "/clientes-busqueda",
        (
            "clientes.riesgo.consultar",
            "clientes.consultar",
        ),
    ),
    _f(
        "cuentas.abrir",
        "Abrir cuenta",
        "Cuentas",
        REGISTRO,
        (
            ("POST", Q),
            ("GET", Q + "/{idCuenta}/formulario-apertura"),
            ("POST", Q + "/{idCuenta}/anulacion"),
            ("POST", Q + "/{idCuenta}/autorizados"),
            ("POST", Q + "/{idCuenta}/autorizados/{idAut}/fin"),
        ),
        "/cuentas/abrir",
    ),
    _f(
        "cuentas.consultar",
        "Consultar cuentas",
        "Cuentas",
        (*ATENCION, "CUMPLIMIENTO"),
        (
            ("GET", Q),
            ("POST", Q + "/busqueda"),
            ("GET", Q + "/{idCuenta}"),
            ("GET", Q + "/{idCuenta}/autorizados"),
            ("GET", Q + "/{idCuenta}/eventos"),
            ("GET", Q + "/{idCuenta}/intereses"),
            ("GET", Q + "/{idCuenta}/certificados-aportacion"),
        ),
        "/cuentas",
    ),
    _f(
        "cuentas.verNumero",
        "Revelar número de cuenta",
        "Cuentas",
        ("SUPERVISOR", "CUMPLIMIENTO"),
        (
            ("POST", Q + "/{idCuenta}/revelacion/desafio"),
            ("POST", Q + "/{idCuenta}/revelacion"),
        ),
        "/cuentas",
        ("cuentas.consultar",),
        delegable=False,
    ),
    _f(
        "cuentas.certificados.entregar",
        "Entregar certificados de aportación",
        "Cuentas",
        ATENCION,
        (
            (
                "POST",
                Q + "/{idCuenta}/certificados-aportacion/{idCertificado}/copias",
            ),
        ),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "cuentas.cierre.consultar",
        "Consultar requisitos y certificado de cierre",
        "Cuentas",
        ("ASESOR", "SUPERVISOR", "ADMIN", "CUMPLIMIENTO"),
        (
            ("GET", Q + "/{idCuenta}/cierre"),
            ("GET", Q + "/{idCuenta}/certificado-cierre"),
            ("GET", Q + "/{idCuenta}/liquidacion-aportes"),
        ),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "cuentas.cierre.solicitar",
        "Solicitar cierre de cuenta",
        "Cuentas",
        ("ASESOR", "ADMIN"),
        (
            ("POST", Q + "/{idCuenta}/cierre"),
            ("POST", Q + "/{idCuenta}/cierre/liquidacion-intereses"),
            ("POST", Q + "/{idCuenta}/liquidacion-aportes"),
            ("POST", Q + "/{idCuenta}/liquidacion-aportes/pago-ahorro"),
        ),
        "/cuentas",
        ("cuentas.cierre.consultar",),
    ),
    _f(
        "cuentas.verSaldo",
        "Consultar saldo",
        "Cuentas",
        (*ATENCION, "CUMPLIMIENTO"),
        (("GET", Q + "/{idCuenta}/saldo"),),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "cuentas.verMovimientos",
        "Consultar movimientos",
        "Cuentas",
        (*ATENCION, "CUMPLIMIENTO"),
        (("GET", Q + "/{idCuenta}/movimientos"),),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "cuentas.cambiarEstado",
        "Cambiar estado de cuenta",
        "Cuentas",
        ("ASESOR", "SUPERVISOR", "CUMPLIMIENTO"),
        (
            ("PATCH", Q + "/{idCuenta}/estado"),
            ("GET", Q + "/catalogos/motivos-bloqueo"),
        ),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "cuentas.retenciones",
        "Gestionar retenciones",
        "Cuentas",
        ("SUPERVISOR", "CUMPLIMIENTO"),
        (
            ("GET", Q + "/{idCuenta}/retenciones"),
            ("POST", Q + "/{idCuenta}/retenciones"),
            ("POST", Q + "/{idCuenta}/retenciones/{idRet}/liberacion"),
        ),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "cuentas.ejecutarRetencionJudicial",
        "Solicitar pago de retención judicial",
        "Cuentas",
        ("CUMPLIMIENTO",),
        (("POST", Q + "/{idCuenta}/retenciones/{idRet}/ejecucion"),),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "cuentas.cupos.consultar",
        "Consultar cupos",
        "Cuentas",
        GESTORES,
        (("GET", Q + "/{idCuenta}/cupos"),),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "cuentas.cupos.modificar",
        "Modificar cupos",
        "Cuentas",
        ("ASESOR", "ADMIN", "SUPERVISOR"),
        (("PUT", Q + "/{idCuenta}/cupos/{idCanal}"),),
        "/cuentas",
        ("cuentas.cupos.consultar",),
    ),
    _f(
        "cuentas.cupos.verHistorial",
        "Ver historial de cupos",
        "Cuentas",
        AUDITORIA,
        (("GET", Q + "/{idCuenta}/cupos/{idCanal}/historial"),),
        "/cuentas",
    ),
    _f(
        "cuentas.subproducto",
        "Solicitar cambio de subproducto",
        "Cuentas",
        ("ASESOR",),
        (
            ("GET", Q + "/{idCuenta}/subproductos-destino"),
            ("POST", Q + "/{idCuenta}/subproducto"),
        ),
        "/cuentas",
        ("cuentas.consultar",),
    ),
    _f(
        "tarjetas.emitir",
        "Emitir tarjeta",
        "Tarjetas",
        REGISTRO,
        (("POST", T),),
        "/solicitar-tarjeta",
    ),
    _f(
        "tarjetas.consultar",
        "Consultar tarjetas",
        "Tarjetas",
        GESTORES,
        (("GET", T), ("GET", T + "/por-renovar"), ("GET", T + "/{idTarjeta}")),
        "/tarjetas",
    ),
    _f(
        "tarjetas.cambiarEstado",
        "Cambiar estado de tarjeta",
        "Tarjetas",
        GESTORES,
        (("POST", T + "/{idTarjeta}/estado"), ("PATCH", T + "/{idTarjeta}/envio")),
        "/tarjetas",
        ("tarjetas.consultar",),
    ),
    _f(
        "tarjetas.asignarPin",
        "Asignar PIN",
        "Tarjetas",
        REGISTRO,
        (("POST", T + "/{idTarjeta}/pin"),),
        "/tarjetas",
        ("tarjetas.consultar",),
    ),
    _f(
        "tarjetas.verSobrePin",
        "Consultar sobre PIN",
        "Tarjetas",
        GESTORES,
        (("GET", T + "/{idTarjeta}/sobre-pin"),),
        "/tarjetas",
        ("tarjetas.consultar",),
    ),
    _f(
        "tarjetas.verHistorial",
        "Ver historial de tarjeta",
        "Tarjetas",
        AUDITORIA,
        (("GET", T + "/{idTarjeta}/historial"),),
        "/tarjetas",
    ),
    _f(
        APROBAR_SOLICITUD_TARJETA,
        "Resolver solicitudes de tarjeta",
        "Tarjetas",
        ("SUPERVISOR", "ADMIN"),
        (),
        "/aprobaciones",
        delegable=False,
    ),
    _f(
        APROBAR_DESBLOQUEO_TARJETA,
        "Autorizar desbloqueo de tarjeta",
        "Tarjetas",
        ("SUPERVISOR", "ADMIN"),
        (),
        "/tarjetas",
        ("tarjetas.cambiarEstado",),
        delegable=False,
    ),
    _f(
        "entidad.consultar",
        "Consultar cooperativa",
        "Organización",
        REGISTRO,
        (
            ("GET", "/api/v1/organizacion/entidad"),
            ("GET", "/api/v1/organizacion/entidad/segmentos"),
        ),
        "/organizacion/entidad",
    ),
    _f(
        "entidad.crear",
        "Crear cooperativa",
        "Organización",
        ("ADMIN",),
        (("POST", "/api/v1/organizacion/entidad"),),
        "/organizacion/entidad",
        ("entidad.consultar",),
    ),
    _f(
        "entidad.editar",
        "Editar cooperativa",
        "Organización",
        ("ADMIN",),
        (
            ("PATCH", "/api/v1/organizacion/entidad"),
            ("POST", "/api/v1/organizacion/entidad/operacion-terceros"),
            ("POST", "/api/v1/organizacion/entidad/segmentos"),
        ),
        "/organizacion/entidad",
        ("entidad.consultar",),
    ),
    _f(
        "agencias.consultar",
        "Consultar agencias",
        "Organización",
        ("ADMIN", "SUPERVISOR", "AUDITOR"),
        (
            ("GET", "/api/v1/agencias/{id_agencia}"),
            ("GET", "/api/v1/organizacion/agencias"),
            ("GET", "/api/v1/organizacion/agencias/{id_agencia}"),
            ("GET", "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales"),
            *_lecturas_personales(_CAMPOS_OFICINA),
            ("GET", "/api/v1/organizacion/agencias/{id_agencia}/bovedas"),
            ("GET", "/api/v1/organizacion/agencias/{id_agencia}/cierre"),
            ("GET", "/api/v1/organizacion/actividades-oficina"),
            (
                "GET",
                "/api/v1/organizacion/actividades-oficina/transacciones-interbancarias",
            ),
            ("GET", "/api/v1/organizacion/autorizaciones-operacion"),
        ),
        "/organizacion/agencias",
    ),
    _f(
        "agencias.crear",
        "Crear agencia",
        "Organización",
        ("ADMIN",),
        (
            ("POST", "/api/v1/agencias"),
            ("POST", "/api/v1/organizacion/agencias"),
        ),
        "/organizacion/agencias",
        ("agencias.consultar",),
    ),
    _f(
        "agencias.editar",
        "Editar agencia",
        "Organización",
        ("ADMIN",),
        (
            ("PATCH", "/api/v1/agencias/{id_agencia}"),
            ("PATCH", "/api/v1/organizacion/agencias/{id_agencia}"),
            ("PUT", "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales"),
            ("PUT", _CAMPOS_OFICINA),
            ("POST", "/api/v1/organizacion/agencias/{id_agencia}/bovedas"),
            ("POST", "/api/v1/organizacion/agencias/{id_agencia}/cierre/reasignacion"),
            ("PUT", "/api/v1/organizacion/actividades-oficina/{tipoAgencia}"),
            ("POST", "/api/v1/organizacion/autorizaciones-operacion"),
            (
                "PATCH",
                "/api/v1/organizacion/agencias/{id_agencia}/bovedas/{idBoveda}/estado",
            ),
        ),
        "/organizacion/agencias",
        ("agencias.consultar",),
    ),
    _f(
        "agencias.cambiarEstado",
        "Cambiar estado de agencia",
        "Organización",
        ("ADMIN",),
        (
            ("PATCH", "/api/v1/agencias/{id_agencia}/estado"),
            ("PATCH", "/api/v1/organizacion/agencias/{id_agencia}/estado"),
            ("POST", "/api/v1/organizacion/agencias/{id_agencia}/restauracion"),
            ("POST", "/api/v1/organizacion/agencias/{id_agencia}/cierre"),
        ),
        "/organizacion/agencias",
        ("agencias.consultar",),
    ),
    _f(
        "productos.consultar",
        "Consultar productos",
        "Productos",
        PERMISOS["prd-consultar"],
        tuple(
            ("GET", P + s)
            for s in (
                "",
                "/tipos",
                "/{id_producto}",
                "/{id_producto}/historial",
                "/{id_producto}/campos-adicionales",
                "/{id_producto}/vinculos",
                "/subproductos/{id_sub_producto}/ficha",
                "/subproductos/{id_sub_producto}/historial",
                "/subproductos/{id_sub_producto}/vinculos",
                "/subproductos/{id_sub_producto}/cupos",
                "/subproductos/{id_sub_producto}/restricciones",
                "/subproductos/{id_sub}/vigencias",
                "/subproductos/{id_sub}/numeracion",
                "/subproductos/{id_sub}/activacion",
                "/subproductos/{id_sub}/regla-calendario",
                "/subproductos/{id_sub}/requisitos",
                "/subproductos/{id_sub}/condiciones",
            )
        )
        + (("GET", G + "/canales/{id_canal}/productos"),)
        + _lecturas_personales(_CAMPOS_PRODUCTO),
        "/productos",
    ),
    _f(
        "productos.editar",
        "Crear y editar productos y subproductos",
        "Productos",
        PERMISOS["prd-editar"],
        (
            ("POST", P),
            ("PATCH", P + "/{id_producto}"),
            ("PUT", P + "/{id_producto}/campos-adicionales"),
            ("PUT", _CAMPOS_PRODUCTO),
            ("POST", P + "/{id_producto}/subproductos"),
            ("PATCH", P + "/subproductos/{id_sub_producto}"),
        ),
        "/productos",
        ("productos.consultar",),
    ),
    _f(
        "productos.estado",
        "Solicitar cambios de estado de productos",
        "Productos",
        PERMISOS["prd-estado"],
        (
            ("POST", P + "/{id_producto}/estado"),
            ("POST", P + "/subproductos/{id_sub_producto}/estado"),
        ),
        "/productos",
        ("productos.consultar",),
    ),
    _f(
        "productos.eliminar",
        "Eliminar producto",
        "Productos",
        PERMISOS["prd-editar"],
        (("DELETE", P + "/{id_producto}"),),
        "/productos",
        ("productos.consultar",),
    ),
    _f(
        "productos.configurar",
        "Configurar vinculos de productos",
        "Productos",
        PERMISOS["prd-editar"],
        tuple(
            ("PUT", P + s)
            for s in (
                "/{id_producto}/vinculos",
                "/subproductos/{id_sub_producto}/vinculos",
                "/subproductos/{id_sub}/requisitos",
            )
        ),
        "/productos",
        ("productos.consultar",),
    ),
    _f(
        "productos.programar",
        "Programar condiciones, cupos y restricciones",
        "Productos",
        PERMISOS["prd-condicion"],
        (
            ("PUT", P + "/subproductos/{id_sub_producto}/cupos"),
            ("PUT", P + "/subproductos/{id_sub_producto}/restricciones"),
            ("PUT", P + "/subproductos/{id_sub}/regla-calendario"),
            ("POST", P + "/subproductos/{id_sub}/condiciones"),
            ("DELETE", P + "/subproductos/{id_sub}/condiciones/{id_registro}"),
            ("PATCH", P + "/subproductos/{id_sub}/condiciones/{id_registro}"),
            ("PATCH", P + "/subproductos/{id_sub}/cupos/{id_registro}"),
            ("POST", P + "/subproductos/{id_sub}/restricciones"),
            ("DELETE", P + "/subproductos/{id_sub}/restricciones/{id_registro}"),
            ("PATCH", P + "/subproductos/{id_sub}/restricciones/{id_registro}"),
            ("POST", P + "/subproductos/{id_sub}/restricciones/{id_registro}/fin"),
            (
                "DELETE",
                P + "/subproductos/{id_sub}/cupos/programaciones/{id_programacion}",
            ),
        ),
        "/productos",
        ("productos.consultar",),
        delegable=False,
    ),
    _f(
        "productos.numeracion",
        "Solicitar reglas de numeracion de cuentas",
        "Productos",
        PERMISOS["prd-numeracion"],
        (
            ("PUT", P + "/subproductos/{id_sub}/numeracion"),
            ("POST", P + "/subproductos/{id_sub}/numeracion/ejemplo"),
        ),
        "/productos",
        ("productos.consultar",),
        delegable=False,
    ),
    _f(
        "productos.exportar",
        "Exportar ficha de producto",
        "Productos",
        PERMISOS["prd-consultar"],
        (("GET", P + "/subproductos/{id_sub_producto}/ficha/imprimible"),),
        "/productos",
        ("productos.consultar",),
    ),
    _f(
        "catalogos.consultar",
        "Consultar administración de catálogos",
        "Catálogos",
        GESTORES,
        (
            ("GET", G + "/administracion"),
            ("GET", G + "/administracion/{clave}"),
            ("GET", G + "/canales/{id_canal}/horario"),
            ("GET", G + "/canales/{id_canal}/operaciones"),
            ("GET", G + "/tipos-transaccion-propios"),
            ("GET", G + "/canales/{id_canal}/campos-adicionales"),
            *_lecturas_personales(_CAMPOS_CANAL),
            ("GET", G + "/ciiu/homologaciones/{actividad}"),
            ("GET", G + "/propios"),
            ("GET", G + "/oficiales"),
            ("GET", G + "/oficiales/{catalogo}/ediciones"),
            ("GET", G + "/oficiales/{catalogo}/valores"),
            ("GET", G + "/propios/{id_catalogo}/vigentes"),
        ),
        "/catalogos",
    ),
    _f(
        "catalogos.crear",
        "Crear registro de catálogo o tasa",
        "Catálogos",
        ("ADMIN",),
        (
            ("POST", G + "/ciiu/importaciones"),
            ("POST", G + "/ciiu/importaciones/{id_carga}/aplicar"),
            ("POST", G + "/geografia/importaciones"),
            ("POST", G + "/geografia/importaciones/{id_carga}/aplicar"),
            ("POST", G + "/oficiales/{catalogo}/importaciones"),
            ("POST", G + "/oficiales/importaciones/{id_carga}/aplicar"),
            ("POST", G + "/propios"),
            ("GET", G + "/propios/{id_catalogo}/versiones"),
            ("POST", G + "/propios/{id_catalogo}/versiones"),
            ("POST", G + "/administracion/{clave}"),
            ("POST", G + "/ciiu/homologaciones/{actividad}"),
            ("POST", G + "/tasas-interes"),
            ("POST", G + "/tipos-documento"),
            ("POST", G + "/tipos-transaccion-propios"),
        ),
        "/catalogos",
        ("catalogos.consultar",),
    ),
    _f(
        "catalogos.editar",
        "Editar registro de catálogo",
        "Catálogos",
        ("ADMIN",),
        (
            ("PATCH", G + "/administracion/{clave}/{id_registro}"),
            ("PUT", G + "/canales/{id_canal}/horario/{dia}"),
            ("PUT", G + "/canales/{id_canal}/campos-adicionales"),
            ("PUT", _CAMPOS_CANAL),
            ("PATCH", G + "/tipos-documento/{codigo}"),
            ("PUT", G + "/tipos-transaccion-propios/{codigo}"),
        ),
        "/catalogos",
        ("catalogos.consultar",),
    ),
    _f(
        "catalogos.eliminar",
        "Eliminar registro de catálogo",
        "Catálogos",
        ("ADMIN",),
        (("DELETE", G + "/administracion/{clave}/{id_registro}"),),
        "/catalogos",
        (
            "catalogos.consultar",
            "catalogos.confirmar",
        ),
    ),
    _f(
        "catalogos.confirmar",
        "Confirmar cambio de catálogo",
        "Catálogos",
        ("ADMIN",),
        (("POST", G + "/administracion/{clave}/confirmacion"),),
        "/catalogos",
        ("catalogos.consultar",),
    ),
    _f(
        "contabilidad.cuentas.consultar",
        "Consultar plan de cuentas",
        "Contabilidad",
        PLAN_CUENTAS,
        (("GET", B + "/cuentas-contables"),),
        "/contabilidad",
    ),
    _f(
        "contabilidad.cuentas.editar",
        "Crear y editar cuentas contables",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (
            ("POST", B + "/cuentas-contables"),
            ("PATCH", B + "/cuentas-contables/{idCuentaContable}"),
            ("PATCH", B + "/cuentas-contables/{idCuentaContable}/estado"),
        ),
        "/contabilidad",
        ("contabilidad.cuentas.consultar",),
    ),
    _f(
        "contabilidad.cuentas.eliminar",
        "Eliminar cuenta contable",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (("DELETE", B + "/cuentas-contables/{idCuentaContable}"),),
        "/contabilidad",
        ("contabilidad.cuentas.consultar",),
    ),
    # E2-04 (#373): tipos de asiento (no se crean) y conceptos (no se eliminan)
    _f(
        "contabilidad.tiposConceptos.consultar",
        "Consultar tipos de asiento y conceptos contables",
        "Contabilidad",
        ("CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"),
        (("GET", B + "/tipos-asiento"), ("GET", B + "/conceptos")),
        "/contabilidad",
    ),
    _f(
        "contabilidad.tiposConceptos.editar",
        "Editar tipos de asiento y mantener conceptos contables",
        "Contabilidad",
        PERMISOS["con-plantilla-editar"],
        (
            ("PATCH", B + "/tipos-asiento/{idTipoAsiento}"),
            ("POST", B + "/conceptos"),
            ("PATCH", B + "/conceptos/{idConceptoContable}"),
        ),
        "/contabilidad",
        ("contabilidad.tiposConceptos.consultar",),
    ),
    _f(
        "contabilidad.importaciones.preparar",
        "Preparar importación contable",
        "Contabilidad",
        PERMISOS["con-cuenta-editar"],
        (("POST", B + "/cuentas/importaciones"),),
        "/contabilidad",
        (
            "contabilidad.cuentas.consultar",
            "contabilidad.importaciones.consultar",
        ),
    ),
    _f(
        "contabilidad.importaciones.consultar",
        "Consultar importación contable",
        "Contabilidad",
        PERMISOS["con-cuenta-editar"],
        (("GET", B + "/cuentas/importaciones/{id_importacion}"),),
        "/contabilidad",
    ),
    _f(
        "contabilidad.importaciones.aplicar",
        "Aplicar importación contable",
        "Contabilidad",
        PERMISOS["con-cuenta-editar"],
        (("POST", B + "/cuentas/importaciones/{id_importacion}/aplicar"),),
        "/contabilidad",
        ("contabilidad.importaciones.consultar",),
    ),
    _f(
        "contabilidad.plantillas.consultar",
        "Consultar plantillas contables",
        "Contabilidad",
        ("ADMIN", "SUPERVISOR", "AUDITOR", "CONTADOR"),
        (
            ("GET", B + "/plantillas"),
            ("GET", B + "/plantillas/catalogos"),
            ("GET", B + "/reglas-contables"),
            ("GET", B + "/plantillas/{id_plantilla}/solicitudes"),
            ("GET", B + "/tipos-asiento/{id_tipo}/plantillas"),
            ("GET", B + "/plantillas/{id_plantilla}"),
        ),
        "/contabilidad/plantillas",
    ),
    _f(
        "contabilidad.plantillas.editar",
        "Simular y crear versiones de plantillas",
        "Contabilidad",
        PERMISOS["con-plantilla-editar"],
        (
            ("POST", B + "/tipos-asiento/{id_tipo}/plantillas"),
            ("POST", B + "/plantillas/simulaciones"),
            ("POST", B + "/plantillas/{id_plantilla}/solicitudes"),
        ),
        "/contabilidad/plantillas",
        ("contabilidad.plantillas.consultar",),
    ),
    _f(
        "contabilidad.cuentasProducto.consultar",
        "Consultar cuentas contables de los productos",
        "Contabilidad",
        PERMISOS["prd-consultar"],
        (
            ("GET", B + "/cuentas-producto/clases"),
            ("GET", B + "/cuentas-producto/tipos/{id_tipo}"),
            ("GET", B + "/cuentas-producto/subproductos/{id_sub}"),
        ),
        "/contabilidad/cuentas-producto",
    ),
    _f(
        "contabilidad.cuentasProducto.editar",
        "Solicitar asignaciones de cuentas a productos",
        "Contabilidad",
        PERMISOS["con-cuenta-editar"],
        (("PUT", B + "/cuentas-producto/tipos/{id_tipo}"),),
        "/contabilidad/cuentas-producto",
        ("contabilidad.cuentasProducto.consultar",),
        delegable=False,
    ),
    _f(
        "contabilidad.asientos.consultar",
        "Consultar asientos",
        "Contabilidad",
        ASIENTOS,
        (
            ("GET", B + "/asientos"),
            ("GET", B + "/asientos/{idAsiento}"),
            ("GET", B + "/apertura"),
        ),
        "/contabilidad/asientos",
    ),
    # E4-02 (#453, #454): libro mayor y balance de comprobación, misma lectura contable
    _f(
        "contabilidad.libros.consultar",
        "Consultar el libro mayor y el balance de comprobación",
        "Contabilidad",
        ASIENTOS,
        (
            ("GET", B + "/cuentas-contables/{idCuentaContable}/mayor"),
            ("GET", B + "/balance-comprobacion"),
            # #455: la descarga exige además el permiso org-exportar
            ("GET", B + "/asientos/export"),
            ("GET", B + "/cuentas-contables/{idCuentaContable}/mayor/export"),
        ),
        "/contabilidad/asientos",
        ("contabilidad.asientos.consultar",),
    ),
    # E4-04 (#383): el envío y el reverso quedan pendientes de aprobación (E0-08)
    _f(
        "contabilidad.asientos.registrar",
        "Registrar asientos manuales",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (
            ("POST", B + "/asientos"),
            ("PUT", B + "/asientos/{idAsiento}"),
            ("POST", B + "/asientos/{idAsiento}/envio"),
            ("POST", B + "/asientos/{idAsiento}/anulacion"),
            ("POST", B + "/apertura/confirmacion"),
        ),
        "/contabilidad/asientos",
        ("contabilidad.asientos.consultar",),
    ),
    _f(
        "contabilidad.asientos.reversar",
        "Solicitar reverso de asientos manuales",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (("POST", B + "/asientos/{idAsiento}/reverso"),),
        "/contabilidad/asientos",
        ("contabilidad.asientos.consultar",),
    ),
    _f(
        "contabilidad.fecha.consultar",
        "Consultar fecha contable",
        "Contabilidad",
        ROLES,
        (
            ("GET", B + "/fechas-contables/actual"),
            ("GET", B + "/fechas-contables/{fecha}"),
        ),
        "/contabilidad/fecha-contable",
    ),
    # E4-05 (#2357): sin segunda persona, como los feriados
    _f(
        "contabilidad.calendario.generar",
        "Generar el calendario contable del año",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (
            ("GET", B + "/calendario"),
            ("POST", B + "/calendario/{anio}"),
        ),
        "/contabilidad/fecha-contable",
        ("contabilidad.fecha.consultar",),
    ),
    # E4-06 (#384): cierre diario. Sin segunda persona: lo bloquean las verificaciones
    _f(
        "contabilidad.cierre.consultar",
        "Consultar el cierre diario pendiente",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (("GET", B + "/cierres-diarios/pendiente"),),
        "/contabilidad/fecha-contable",
        ("contabilidad.fecha.consultar",),
    ),
    _f(
        "contabilidad.cierre.cerrar",
        "Cerrar el día contable",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (("POST", B + "/cierres-diarios"),),
        "/contabilidad/fecha-contable",
        ("contabilidad.cierre.consultar",),
    ),
    # E4-07 (#385): cierre mensual. Lo aprueba otra persona en E0-08
    # (CON-CIERRE-MENSUAL, con-plantilla-aprobar)
    _f(
        "contabilidad.cierreMensual.consultar",
        "Consultar el cierre mensual",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (
            ("GET", B + "/periodos/{anio}/{mes}/cierre"),
            ("GET", B + "/redenciones-aportes/control-anual"),
        ),
        "/contabilidad/fecha-contable",
        ("contabilidad.fecha.consultar",),
    ),
    _f(
        "contabilidad.cierreMensual.solicitar",
        "Solicitar el cierre del mes contable",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (
            ("POST", B + "/periodos/{anio}/{mes}/cierre"),
            ("POST", B + "/aprobacion-estados"),
            ("POST", B + "/redenciones-aportes/asignacion"),
        ),
        "/contabilidad/fecha-contable",
        ("contabilidad.cierreMensual.consultar",),
    ),
    # E4-09 (#506): cálculo del Seguro de Depósitos del mes (solo lectura)
    _f(
        "contabilidad.seguroDepositos.consultar",
        "Consultar el Seguro de Depósitos del mes",
        "Contabilidad",
        ("CONTADOR", "ADMIN", "SUPERVISOR"),
        (("GET", B + "/periodos/{anio}/{mes}/seguro-depositos"),),
        "/contabilidad/fecha-contable",
        ("contabilidad.fecha.consultar",),
    ),
    _f(
        "usuarios.consultar",
        "Consultar usuarios",
        "Seguridad",
        ("ADMIN",),
        (
            ("GET", U),
            ("POST", U + "/busqueda"),
            ("GET", U + "/{idUsuario}"),
            ("GET", U + "/{idUsuario}/agencias"),
            ("GET", U + "/{idUsuario}/agencias/historial"),
            ("GET", U + "/{idUsuario}/historial"),
        ),
        "/usuarios",
    ),
    _f(
        "usuarios.administrar",
        "Administrar usuarios, roles y agencias",
        "Seguridad",
        ("ADMIN",),
        (
            ("POST", U),
            ("PATCH", U + "/{idUsuario}"),
            ("DELETE", U + "/{idUsuario}/sesiones"),
            ("GET", "/api/v1/seguridad/sesiones"),
            ("DELETE", "/api/v1/seguridad/sesiones/{huella}"),
            ("DELETE", "/api/v1/seguridad/usuarios/{idUsuario}/sesiones"),
            ("PUT", U + "/{idUsuario}/roles"),
            ("POST", U + "/directorio/movimientos"),
            ("GET", U + "/{idUsuario}/excepcion-mfa"),
            ("POST", U + "/{idUsuario}/excepcion-mfa"),
            ("GET", U + "/acceso/politica"),
            ("GET", U + "/{idUsuario}/acceso"),
            ("POST", U + "/{idUsuario}/acceso/desbloquear"),
            ("POST", U + "/directorio/sincronizar"),
            ("PUT", U + "/{idUsuario}/agencias"),
            ("PUT", U + "/{idUsuario}/agencia"),
        ),
        "/usuarios",
        delegable=False,
    ),
)

POR_ID = {f.id: f for f in FUNCIONES}


def _patron(ruta: str) -> re.Pattern[str]:
    return re.compile(
        "".join(
            "[^/]+" if parte.startswith("{") else re.escape(parte)
            for parte in re.split(r"(\{[^}]+\})", ruta)
        )
    )


OPERACIONES = tuple(
    (metodo, _patron(ruta), funcion.id)
    for metodo, ruta, funcion in sorted(
        (
            (metodo, ruta, funcion)
            for funcion in FUNCIONES
            for metodo, ruta in funcion.operaciones
        ),
        key=lambda fila: fila[1].count("{"),
    )
)


def funcion_api(metodo: str, ruta: str) -> str | None:
    return next(
        (
            id_
            for verbo, patron, id_ in OPERACIONES
            if verbo == metodo and patron.fullmatch(ruta)
        ),
        None,
    )


def valor_inicial(funcion: str, rol: str) -> bool:
    return rol in POR_ID[funcion].roles_iniciales


def catalogo_valido() -> bool:
    parejas = [op for f in FUNCIONES for op in f.operaciones]
    return (
        len(POR_ID) == len(FUNCIONES)
        and len(parejas) == len(set(parejas))
        and all(set(f.roles_iniciales) <= set(ROLES) for f in FUNCIONES)
        and all(d in POR_ID for f in FUNCIONES for d in f.dependencias)
    )
