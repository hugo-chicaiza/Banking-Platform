"""Restricción adicional por sección: nunca reemplaza roles, permisos o agencia.

La clasificación usa método y ruta completa. Los selectores compartidos conservan
sus reglas anteriores; una API sensible no acepta un origen/pantalla del cliente
como excusa para eludir el acceso retirado.
"""

import re

from fastapi import Request

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.security.auth import Usuario
from app.modules.seguridad.accesos import efectivos

RUTAS_SECCION = {
    "parametros.consultar": "/parametros",
    "clientes.registrar": "/registrar-cliente",
    "clientes.consultar": "/clientes-busqueda",
    "cuentas.abrir": "/cuentas/abrir",
    "cuentas.consultar": "/cuentas",
    "tarjetas.emitir": "/solicitar-tarjeta",
    "tarjetas.consultar": "/tarjetas",
    "organizacion.entidad": "/organizacion/entidad",
    "organizacion.agencias": "/organizacion/agencias",
    "productos.consultar": "/productos",
    "catalogos.consultar": "/catalogos",
    "contabilidad.plan": "/contabilidad",
    "contabilidad.asientos": "/contabilidad/asientos",
    "contabilidad.fecha": "/contabilidad/fecha-contable",
    "seguridad.usuarios": "/usuarios",
    "seguridad.roles": "/seguridad/roles",
}

RUTAS_POR_SECCION: dict[str, tuple[tuple[str, str], ...]] = {
    "parametros.consultar": (
        ("POST", "/api/v1/parametros/campos-adicionales/{ambito}"),
        ("PUT", "/api/v1/parametros/personalizacion/etiquetas/{clave}/{idioma}"),
        (
            "PUT",
            "/api/v1/parametros/personalizacion/ayuda/{pantalla}/{version}/{idioma}",
        ),
        ("GET", "/api/v1/parametros/personalizacion/comprobantes/ventanilla"),
        ("PUT", "/api/v1/parametros/personalizacion/comprobantes/ventanilla"),
        ("GET", "/api/v1/parametros/limites-operacion"),
        ("GET", "/api/v1/parametros/limites-operacion/acumulado"),
        ("GET", "/api/v1/parametros/limites-operacion/grupos"),
        ("POST", "/api/v1/parametros/limites-operacion"),
        ("PATCH", "/api/v1/parametros/limites-operacion/{id_limite}"),
        ("GET", "/api/v1/parametros"),
        ("GET", "/api/v1/parametros/{clave}"),
        ("POST", "/api/v1/parametros/{clave}/valores"),
        ("DELETE", "/api/v1/parametros/{clave}/valores/{id_valor}"),
        ("PATCH", "/api/v1/parametros/{clave}/valores/{id_valor}"),
        ("GET", "/api/v1/parametros/series-indices"),
        ("POST", "/api/v1/parametros/series-indices"),
        ("GET", "/api/v1/parametros/series-indices/{codigo}/valores"),
        ("POST", "/api/v1/parametros/series-indices/{codigo}/valores"),
    ),
    "clientes.registrar": (
        ("GET", "/api/v1/clientes/registro/requisitos"),
        ("GET", "/api/v1/clientes/registro/tutores/{idTutor}/correo"),
        ("POST", "/api/v1/clientes/validaciones/documento"),
        ("POST", "/api/v1/clientes/validaciones/parecidos"),
        ("POST", "/api/v1/clientes"),
        ("POST", "/api/v1/clientes/alta-temporal"),
        ("GET", "/api/v1/clientes/alta-temporal/clases"),
        ("POST", "/api/v1/clientes/alta-temporal/{tramite}/archivos"),
        ("POST", "/api/v1/clientes/alta-temporal/{tramite}/confirmacion"),
        ("POST", "/api/v1/clientes/reincorporaciones"),
    ),
    "clientes.consultar": (
        ("POST", "/api/v1/clientes/busqueda"),
        ("GET", "/api/v1/clientes/{idCliente}/relaciones/firmantes"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/firmantes"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/firmantes/{idRelacion}/fin"),
        ("GET", "/api/v1/clientes/{idCliente}/relaciones/personales"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/personales"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/personales/{idRelacion}/fin"),
        ("GET", "/api/v1/clientes/{idCliente}/relaciones/tutor"),
        ("GET", "/api/v1/clientes/{idCliente}/relaciones/representacion"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/representacion"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/tutor"),
        ("POST", "/api/v1/clientes/{idCliente}/relaciones/tutor/relevo"),
        (
            "GET",
            "/api/v1/clientes/{idCliente}/relaciones/tutor/candidatos/{idTutor}/correo",
        ),
        ("GET", "/api/v1/clientes/{idCliente}/contacto-tutor"),
        ("GET", "/api/v1/clientes/{idCliente}/contacto-tutor/revision"),
        ("PUT", "/api/v1/clientes/{idCliente}/contacto-tutor"),
        ("POST", "/api/v1/clientes/busqueda/exportacion"),
        ("GET", "/api/v1/clientes/{idCliente}"),
        ("GET", "/api/v1/clientes/{idCliente}/campos-adicionales"),
        ("PUT", "/api/v1/clientes/{idCliente}/campos-adicionales"),
        ("GET", "/api/v1/clientes/{idCliente}/consultas-externas"),
        ("POST", "/api/v1/clientes/{idCliente}/consultas-externas"),
        ("POST", "/api/v1/clientes/{idCliente}/consultas-externas/consentimientos"),
        (
            "DELETE",
            "/api/v1/clientes/{idCliente}/consultas-externas/consentimientos/{idConsentimiento}",
        ),
        ("GET", "/api/v1/clientes/{idCliente}/campos-adicionales/personales"),
        ("PUT", "/api/v1/clientes/{idCliente}/campos-adicionales/personales"),
        (
            "POST",
            "/api/v1/clientes/{idCliente}/campos-adicionales/personales/revelacion/desafio",
        ),
        (
            "POST",
            "/api/v1/clientes/{idCliente}/campos-adicionales/personales/revelacion",
        ),
        ("POST", "/api/v1/clientes/{idCliente}/revelacion/desafio"),
        ("POST", "/api/v1/clientes/{idCliente}/revelacion"),
        ("PATCH", "/api/v1/clientes/{idCliente}"),
        ("PATCH", "/api/v1/clientes/{idCliente}/estado"),
        ("GET", "/api/v1/clientes/{idCliente}/historial"),
        ("GET", "/api/v1/clientes/{idCliente}/perfil"),
        ("GET", "/api/v1/clientes/{idCliente}/archivos"),
        ("GET", "/api/v1/clientes/{idCliente}/archivos/clases"),
        ("POST", "/api/v1/clientes/{idCliente}/archivos"),
        ("GET", "/api/v1/clientes/{idCliente}/archivos/{idArchivo}/contenido"),
        ("GET", "/api/v1/clientes/{idCliente}/documentos"),
        ("POST", "/api/v1/clientes/{idCliente}/documentos"),
        ("PATCH", "/api/v1/clientes/{idCliente}/documentos/{idDocumento}"),
        ("PUT", "/api/v1/clientes/{idCliente}/documentos/{idDocumento}/principal"),
        ("GET", "/api/v1/clientes/{idCliente}/direcciones"),
        ("POST", "/api/v1/clientes/{idCliente}/direcciones"),
        ("PATCH", "/api/v1/clientes/{idCliente}/direcciones/{idDireccion}"),
        ("DELETE", "/api/v1/clientes/{idCliente}/direcciones/{idDireccion}"),
        ("GET", "/api/v1/clientes/{idCliente}/emails"),
        ("POST", "/api/v1/clientes/{idCliente}/emails"),
        ("DELETE", "/api/v1/clientes/{idCliente}/emails/{idEmail}"),
        ("POST", "/api/v1/clientes/{idCliente}/email/verificacion"),
        ("POST", "/api/v1/clientes/{idCliente}/emails/{idEmail}/verificacion"),
        ("GET", "/api/v1/clientes/{idCliente}/evaluaciones-riesgo"),
        ("GET", "/api/v1/clientes/{idCliente}/habilitacion"),
        ("POST", "/api/v1/clientes/{idCliente}/evaluaciones-riesgo"),
        ("GET", "/api/v1/clientes/{idCliente}/evaluaciones-riesgo/estado"),
        ("POST", "/api/v1/clientes/{idCliente}/evaluaciones-riesgo/reevaluaciones"),
    ),
    "cuentas.abrir": (
        ("POST", "/api/v1/cuentas"),
        ("GET", "/api/v1/cuentas/{idCuenta}/formulario-apertura"),
        ("POST", "/api/v1/cuentas/{idCuenta}/anulacion"),
        ("POST", "/api/v1/cuentas/{idCuenta}/autorizados"),
        ("POST", "/api/v1/cuentas/{idCuenta}/autorizados/{idAut}/fin"),
    ),
    "cuentas.consultar": (
        ("GET", "/api/v1/cuentas"),
        ("POST", "/api/v1/cuentas/busqueda"),
        ("POST", "/api/v1/cuentas/{idCuenta}/revelacion"),
        ("POST", "/api/v1/cuentas/{idCuenta}/revelacion/desafio"),
        ("GET", "/api/v1/cuentas/{idCuenta}"),
        ("GET", "/api/v1/cuentas/{idCuenta}/saldo"),
        ("GET", "/api/v1/cuentas/{idCuenta}/autorizados"),
        ("GET", "/api/v1/cuentas/{idCuenta}/eventos"),
        ("GET", "/api/v1/cuentas/{idCuenta}/movimientos"),
        ("GET", "/api/v1/cuentas/{idCuenta}/intereses"),
        ("GET", "/api/v1/cuentas/{idCuenta}/cierre"),
        ("POST", "/api/v1/cuentas/{idCuenta}/cierre"),
        ("POST", "/api/v1/cuentas/{idCuenta}/cierre/liquidacion-intereses"),
        ("GET", "/api/v1/cuentas/{idCuenta}/certificado-cierre"),
        ("GET", "/api/v1/cuentas/{idCuenta}/liquidacion-aportes"),
        ("GET", "/api/v1/cuentas/{idCuenta}/certificados-aportacion"),
        (
            "POST",
            "/api/v1/cuentas/{idCuenta}/certificados-aportacion/{idCertificado}/copias",
        ),
        ("POST", "/api/v1/cuentas/{idCuenta}/liquidacion-aportes"),
        ("POST", "/api/v1/cuentas/{idCuenta}/liquidacion-aportes/pago-ahorro"),
        ("PATCH", "/api/v1/cuentas/{idCuenta}/estado"),
        ("GET", "/api/v1/cuentas/catalogos/motivos-bloqueo"),
        ("GET", "/api/v1/cuentas/{idCuenta}/cupos"),
        ("PUT", "/api/v1/cuentas/{idCuenta}/cupos/{idCanal}"),
        ("GET", "/api/v1/cuentas/{idCuenta}/cupos/{idCanal}/historial"),
        ("GET", "/api/v1/cuentas/{idCuenta}/retenciones"),
        ("POST", "/api/v1/cuentas/{idCuenta}/retenciones"),
        ("POST", "/api/v1/cuentas/{idCuenta}/retenciones/{idRet}/liberacion"),
        ("POST", "/api/v1/cuentas/{idCuenta}/retenciones/{idRet}/ejecucion"),
        ("GET", "/api/v1/cuentas/{idCuenta}/subproductos-destino"),
        ("POST", "/api/v1/cuentas/{idCuenta}/subproducto"),
    ),
    "tarjetas.emitir": (("POST", "/api/v1/tarjetas"),),
    "tarjetas.consultar": (
        ("GET", "/api/v1/tarjetas"),
        ("GET", "/api/v1/tarjetas/por-renovar"),
        ("GET", "/api/v1/tarjetas/{idTarjeta}"),
        ("POST", "/api/v1/tarjetas/{idTarjeta}/estado"),
        ("PATCH", "/api/v1/tarjetas/{idTarjeta}/envio"),
        ("POST", "/api/v1/tarjetas/{idTarjeta}/pin"),
        ("GET", "/api/v1/tarjetas/{idTarjeta}/sobre-pin"),
        ("GET", "/api/v1/tarjetas/{idTarjeta}/historial"),
    ),
    "organizacion.entidad": (
        ("GET", "/api/v1/organizacion/entidad"),
        ("POST", "/api/v1/organizacion/entidad"),
        ("PATCH", "/api/v1/organizacion/entidad"),
        ("GET", "/api/v1/organizacion/entidad/segmentos"),
        ("POST", "/api/v1/organizacion/entidad/segmentos"),
        ("POST", "/api/v1/organizacion/entidad/operacion-terceros"),
    ),
    "organizacion.agencias": (
        ("POST", "/api/v1/agencias"),
        ("GET", "/api/v1/agencias/{id_agencia}"),
        ("PATCH", "/api/v1/agencias/{id_agencia}"),
        ("PATCH", "/api/v1/agencias/{id_agencia}/estado"),
        ("GET", "/api/v1/organizacion/agencias"),
        ("POST", "/api/v1/organizacion/agencias"),
        ("GET", "/api/v1/organizacion/agencias/{id_agencia}"),
        ("PATCH", "/api/v1/organizacion/agencias/{id_agencia}"),
        ("GET", "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales"),
        ("PUT", "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales"),
        (
            "GET",
            "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales/personales",
        ),
        (
            "PUT",
            "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales/personales",
        ),
        (
            "POST",
            "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales/personales/revelacion/desafio",
        ),
        (
            "POST",
            "/api/v1/organizacion/agencias/{id_agencia}/campos-adicionales/personales/revelacion",
        ),
        ("PATCH", "/api/v1/organizacion/agencias/{id_agencia}/estado"),
        ("POST", "/api/v1/organizacion/agencias/{id_agencia}/restauracion"),
        ("GET", "/api/v1/organizacion/agencias/{id_agencia}/cierre"),
        ("POST", "/api/v1/organizacion/agencias/{id_agencia}/cierre"),
        ("POST", "/api/v1/organizacion/agencias/{id_agencia}/cierre/reasignacion"),
        ("GET", "/api/v1/organizacion/actividades-oficina"),
        ("PUT", "/api/v1/organizacion/actividades-oficina/{tipoAgencia}"),
        (
            "GET",
            "/api/v1/organizacion/actividades-oficina/transacciones-interbancarias",
        ),
        ("GET", "/api/v1/organizacion/autorizaciones-operacion"),
        ("POST", "/api/v1/organizacion/autorizaciones-operacion"),
        ("GET", "/api/v1/organizacion/agencias/{id_agencia}/bovedas"),
        ("POST", "/api/v1/organizacion/agencias/{id_agencia}/bovedas"),
        (
            "PATCH",
            "/api/v1/organizacion/agencias/{id_agencia}/bovedas/{idBoveda}/estado",
        ),
    ),
    "productos.consultar": (
        ("GET", "/api/v1/productos/{id_producto}/campos-adicionales"),
        ("PUT", "/api/v1/productos/{id_producto}/campos-adicionales"),
        ("GET", "/api/v1/productos/{id_producto}/campos-adicionales/personales"),
        ("PUT", "/api/v1/productos/{id_producto}/campos-adicionales/personales"),
        (
            "POST",
            "/api/v1/productos/{id_producto}/campos-adicionales/personales/revelacion/desafio",
        ),
        (
            "POST",
            "/api/v1/productos/{id_producto}/campos-adicionales/personales/revelacion",
        ),
        ("GET", "/api/v1/contabilidad/cuentas-producto/subproductos/{id_sub}"),
        ("GET", "/api/v1/productos/subproductos/{id_sub}/vigencias"),
        ("GET", "/api/v1/productos/subproductos/{id_sub}/activacion"),
        ("GET", "/api/v1/productos/subproductos/{id_sub}/numeracion"),
        ("PUT", "/api/v1/productos/subproductos/{id_sub}/numeracion"),
        ("POST", "/api/v1/productos/subproductos/{id_sub}/numeracion/ejemplo"),
        ("GET", "/api/v1/productos/subproductos/{id_sub}/regla-calendario"),
        ("PUT", "/api/v1/productos/subproductos/{id_sub}/regla-calendario"),
        ("GET", "/api/v1/productos/subproductos/{id_sub}/condiciones"),
        ("POST", "/api/v1/productos/subproductos/{id_sub}/condiciones"),
        ("DELETE", "/api/v1/productos/subproductos/{id_sub}/condiciones/{id_registro}"),
        ("PATCH", "/api/v1/productos/subproductos/{id_sub}/condiciones/{id_registro}"),
        ("PATCH", "/api/v1/productos/subproductos/{id_sub}/cupos/{id_registro}"),
        ("POST", "/api/v1/productos/subproductos/{id_sub}/restricciones"),
        (
            "DELETE",
            "/api/v1/productos/subproductos/{id_sub}/restricciones/{id_registro}",
        ),
        (
            "PATCH",
            "/api/v1/productos/subproductos/{id_sub}/restricciones/{id_registro}",
        ),
        (
            "POST",
            "/api/v1/productos/subproductos/{id_sub}/restricciones/{id_registro}/fin",
        ),
        (
            "DELETE",
            "/api/v1/productos/subproductos/{id_sub}/cupos/programaciones/{id_programacion}",
        ),
        ("GET", "/api/v1/productos"),
        ("POST", "/api/v1/productos"),
        ("GET", "/api/v1/productos/tipos"),
        ("GET", "/api/v1/productos/{id_producto}"),
        ("GET", "/api/v1/productos/{id_producto}/historial"),
        ("POST", "/api/v1/productos/{id_producto}/estado"),
        ("PATCH", "/api/v1/productos/{id_producto}"),
        ("DELETE", "/api/v1/productos/{id_producto}"),
        ("POST", "/api/v1/productos/{id_producto}/subproductos"),
        ("GET", "/api/v1/productos/{id_producto}/vinculos"),
        ("PUT", "/api/v1/productos/{id_producto}/vinculos"),
        ("GET", "/api/v1/productos/subproductos/{id_sub_producto}/ficha"),
        ("GET", "/api/v1/productos/subproductos/{id_sub_producto}/historial"),
        ("POST", "/api/v1/productos/subproductos/{id_sub_producto}/estado"),
        ("GET", "/api/v1/productos/subproductos/{id_sub_producto}/ficha/imprimible"),
        ("PATCH", "/api/v1/productos/subproductos/{id_sub_producto}"),
        ("GET", "/api/v1/productos/subproductos/{id_sub_producto}/vinculos"),
        ("PUT", "/api/v1/productos/subproductos/{id_sub_producto}/vinculos"),
        ("GET", "/api/v1/productos/subproductos/{id_sub_producto}/cupos"),
        ("PUT", "/api/v1/productos/subproductos/{id_sub_producto}/cupos"),
        ("GET", "/api/v1/productos/subproductos/{id_sub_producto}/restricciones"),
        ("PUT", "/api/v1/productos/subproductos/{id_sub_producto}/restricciones"),
    ),
    "catalogos.consultar": (
        ("POST", "/api/v1/catalogos/ciiu/importaciones"),
        ("POST", "/api/v1/catalogos/ciiu/importaciones/{id_carga}/aplicar"),
        ("POST", "/api/v1/catalogos/geografia/importaciones"),
        ("POST", "/api/v1/catalogos/geografia/importaciones/{id_carga}/aplicar"),
        ("GET", "/api/v1/catalogos/oficiales"),
        ("GET", "/api/v1/catalogos/oficiales/{catalogo}/ediciones"),
        ("GET", "/api/v1/catalogos/oficiales/{catalogo}/valores"),
        ("POST", "/api/v1/catalogos/oficiales/{catalogo}/importaciones"),
        ("POST", "/api/v1/catalogos/oficiales/importaciones/{id_carga}/aplicar"),
        ("GET", "/api/v1/catalogos/propios"),
        ("POST", "/api/v1/catalogos/propios"),
        ("GET", "/api/v1/catalogos/propios/{id_catalogo}/vigentes"),
        ("GET", "/api/v1/catalogos/propios/{id_catalogo}/versiones"),
        ("POST", "/api/v1/catalogos/propios/{id_catalogo}/versiones"),
        ("POST", "/api/v1/catalogos/tipos-documento"),
        ("PATCH", "/api/v1/catalogos/tipos-documento/{codigo}"),
        ("GET", "/api/v1/catalogos/administracion"),
        ("GET", "/api/v1/catalogos/administracion/{clave}"),
        ("GET", "/api/v1/catalogos/canales/{id_canal}/horario"),
        ("GET", "/api/v1/catalogos/canales/{id_canal}/productos"),
        ("GET", "/api/v1/catalogos/canales/{id_canal}/operaciones"),
        ("PUT", "/api/v1/catalogos/canales/{id_canal}/horario/{dia}"),
        ("GET", "/api/v1/catalogos/canales/{id_canal}/campos-adicionales"),
        ("PUT", "/api/v1/catalogos/canales/{id_canal}/campos-adicionales"),
        ("GET", "/api/v1/catalogos/canales/{id_canal}/campos-adicionales/personales"),
        ("PUT", "/api/v1/catalogos/canales/{id_canal}/campos-adicionales/personales"),
        (
            "POST",
            "/api/v1/catalogos/canales/{id_canal}/campos-adicionales/personales/revelacion/desafio",
        ),
        (
            "POST",
            "/api/v1/catalogos/canales/{id_canal}/campos-adicionales/personales/revelacion",
        ),
        ("GET", "/api/v1/catalogos/ciiu/homologaciones/{actividad}"),
        ("POST", "/api/v1/catalogos/ciiu/homologaciones/{actividad}"),
        ("POST", "/api/v1/catalogos/administracion/{clave}"),
        ("POST", "/api/v1/catalogos/administracion/{clave}/confirmacion"),
        ("PATCH", "/api/v1/catalogos/administracion/{clave}/{id_registro}"),
        ("DELETE", "/api/v1/catalogos/administracion/{clave}/{id_registro}"),
        ("POST", "/api/v1/catalogos/tasas-interes"),
    ),
    "contabilidad.plan": (
        ("GET", "/api/v1/contabilidad/cuentas-contables"),
        ("POST", "/api/v1/contabilidad/cuentas-contables"),
        ("PATCH", "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}"),
        ("DELETE", "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}"),
        ("PATCH", "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}/estado"),
        ("POST", "/api/v1/contabilidad/cuentas/importaciones"),
        ("GET", "/api/v1/contabilidad/cuentas/importaciones/{id_importacion}"),
        ("POST", "/api/v1/contabilidad/cuentas/importaciones/{id_importacion}/aplicar"),
        ("GET", "/api/v1/contabilidad/cuentas-producto/clases"),
        ("GET", "/api/v1/contabilidad/cuentas-producto/tipos/{id_tipo}"),
        ("PUT", "/api/v1/contabilidad/cuentas-producto/tipos/{id_tipo}"),
        # E2-04 (#373): tipos de asiento y conceptos contables
        ("GET", "/api/v1/contabilidad/tipos-asiento"),
        ("PATCH", "/api/v1/contabilidad/tipos-asiento/{idTipoAsiento}"),
        ("GET", "/api/v1/contabilidad/conceptos"),
        ("POST", "/api/v1/contabilidad/conceptos"),
        ("PATCH", "/api/v1/contabilidad/conceptos/{idConceptoContable}"),
    ),
    "contabilidad.asientos": (
        ("GET", "/api/v1/contabilidad/asientos"),
        ("GET", "/api/v1/contabilidad/asientos/{idAsiento}"),
        # E4-04 (#383): asientos manuales (contrato)
        ("POST", "/api/v1/contabilidad/asientos"),
        ("PUT", "/api/v1/contabilidad/asientos/{idAsiento}"),
        ("POST", "/api/v1/contabilidad/asientos/{idAsiento}/envio"),
        ("POST", "/api/v1/contabilidad/asientos/{idAsiento}/anulacion"),
        ("POST", "/api/v1/contabilidad/asientos/{idAsiento}/reverso"),
        # E4-08 (#386): inicio desde cero, sin asiento de apertura
        ("GET", "/api/v1/contabilidad/apertura"),
        ("POST", "/api/v1/contabilidad/apertura/confirmacion"),
        # E4-02 (#453, #454): libro mayor y balance de comprobación
        ("GET", "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}/mayor"),
        ("GET", "/api/v1/contabilidad/balance-comprobacion"),
        # #455: exportación del libro diario y del mayor
        ("GET", "/api/v1/contabilidad/asientos/export"),
        (
            "GET",
            "/api/v1/contabilidad/cuentas-contables/{idCuentaContable}/mayor/export",
        ),
    ),
    "contabilidad.fecha": (
        ("GET", "/api/v1/contabilidad/fechas-contables/actual"),
        ("GET", "/api/v1/contabilidad/fechas-contables/{fecha}"),
        # E4-06 (#384): cierre diario, en la pantalla de la fecha contable
        ("GET", "/api/v1/contabilidad/cierres-diarios/pendiente"),
        ("POST", "/api/v1/contabilidad/cierres-diarios"),
        # E4-07 (#385): cierre mensual con aprobación (E0-08)
        ("GET", "/api/v1/contabilidad/periodos/{anio}/{mes}/cierre"),
        ("POST", "/api/v1/contabilidad/periodos/{anio}/{mes}/cierre"),
        ("POST", "/api/v1/contabilidad/aprobacion-estados"),
        ("GET", "/api/v1/contabilidad/redenciones-aportes/control-anual"),
        ("POST", "/api/v1/contabilidad/redenciones-aportes/asignacion"),
        # E4-09 (#506): cálculo del Seguro de Depósitos del mes
        ("GET", "/api/v1/contabilidad/periodos/{anio}/{mes}/seguro-depositos"),
    ),
    "seguridad.usuarios": (
        ("GET", "/api/v1/usuarios"),
        ("POST", "/api/v1/usuarios/busqueda"),
        ("POST", "/api/v1/usuarios"),
        ("GET", "/api/v1/usuarios/{idUsuario}"),
        ("PATCH", "/api/v1/usuarios/{idUsuario}"),
        ("DELETE", "/api/v1/usuarios/{idUsuario}/sesiones"),
        ("GET", "/api/v1/seguridad/sesiones"),
        ("DELETE", "/api/v1/seguridad/sesiones/{huella}"),
        ("DELETE", "/api/v1/seguridad/usuarios/{idUsuario}/sesiones"),
        ("PUT", "/api/v1/usuarios/{idUsuario}/roles"),
        ("POST", "/api/v1/usuarios/directorio/sincronizar"),
        ("POST", "/api/v1/usuarios/directorio/movimientos"),
        ("GET", "/api/v1/usuarios/{idUsuario}/excepcion-mfa"),
        ("POST", "/api/v1/usuarios/{idUsuario}/excepcion-mfa"),
        ("GET", "/api/v1/usuarios/acceso/politica"),
        ("GET", "/api/v1/usuarios/{idUsuario}/acceso"),
        ("POST", "/api/v1/usuarios/{idUsuario}/acceso/desbloquear"),
        ("GET", "/api/v1/usuarios/{idUsuario}/agencias"),
        ("PUT", "/api/v1/usuarios/{idUsuario}/agencias"),
        ("GET", "/api/v1/usuarios/{idUsuario}/agencias/historial"),
        ("GET", "/api/v1/usuarios/{idUsuario}/historial"),
        ("PUT", "/api/v1/usuarios/{idUsuario}/agencia"),
    ),
}

# Consultas mínimas reutilizadas por varios formularios. No son APIs públicas:
# conservan autenticación y sus restricciones actuales.
COMPARTIDAS = (
    *(
        ("GET", "/api/v1/catalogos/" + nombre)
        for nombre in (
            "paises",
            "paises/{codigo_pais}/ciudades",
            "cantones",
            "cantones/{canton}/parroquias",
            "denominaciones",
            "tipos-movimiento-caja",
            "tipos-retencion",
            "motivos-estado-tarjeta/vigentes",
            "canales",
            "redes",
            "sistemas-amortizacion",
            "tasas-interes",
            "comisiones",
            "seguros",
            "agencias",
            "tipos-credito",
            "actividades-economicas",
            "tipos-antecedente",
            "tipos-direccion",
            "tipos-documento",
            "tipos-relacion-cliente",
            "productos",
        )
    ),
    ("GET", "/api/v1/parametros/tema"),
    ("GET", "/api/v1/parametros/personalizacion/etiquetas/{idioma}"),
    ("GET", "/api/v1/parametros/personalizacion/ayuda/{pantalla}/{version}/{idioma}"),
)

# Sin sección equivalente en el editor actual. No se inventa una asignación;
# mantienen su autorización anterior hasta acordar su catálogo de navegación.
FUERA_DEL_EDITOR = (
    ("POST", "/api/v1/contabilidad/cortes-e201"),
    ("GET", "/api/v1/contabilidad/cortes-e201/contexto"),
    ("GET", "/api/v1/contabilidad/cortes-e201/{id_plan}"),
    ("POST", "/api/v1/contabilidad/cortes-e201/{id_plan}/aprobaciones"),
    # Plantillas ya tiene funciones en el editor nuevo. El modo anterior conserva
    # sus permisos WorkOS y no necesita una sección legada adicional.
    ("GET", "/api/v1/contabilidad/plantillas"),
    ("GET", "/api/v1/contabilidad/reglas-contables"),
    ("GET", "/api/v1/contabilidad/plantillas/catalogos"),
    ("GET", "/api/v1/contabilidad/plantillas/{id_plantilla}/solicitudes"),
    ("GET", "/api/v1/contabilidad/tipos-asiento/{id_tipo}/plantillas"),
    ("POST", "/api/v1/contabilidad/tipos-asiento/{id_tipo}/plantillas"),
    ("GET", "/api/v1/contabilidad/plantillas/{id_plantilla}"),
    ("POST", "/api/v1/contabilidad/plantillas/simulaciones"),
    ("POST", "/api/v1/contabilidad/plantillas/{id_plantilla}/solicitudes"),
    ("GET", "/api/v1/parametros/comisiones"),
    ("GET", "/api/v1/parametros/comisiones/{idComision}/tarifa"),
    ("GET", "/api/v1/parametros/comisiones/{idComision}/impuestos"),
    ("POST", "/api/v1/parametros/comisiones/{idComision}/impuestos"),
    ("POST", "/api/v1/parametros/comisiones"),
    ("PATCH", "/api/v1/parametros/comisiones/{idComision}"),
    ("GET", "/api/v1/parametros/exoneraciones"),
    ("POST", "/api/v1/parametros/exoneraciones"),
    ("PATCH", "/api/v1/parametros/exoneraciones/{idExoneracion}"),
    # E1-11 (#368): feriados, como en la rama de E1-11
    ("GET", "/api/v1/parametros/feriados"),
    ("POST", "/api/v1/parametros/feriados"),
    ("PATCH", "/api/v1/parametros/feriados/{id_feriado}"),
    ("DELETE", "/api/v1/parametros/feriados/{id_feriado}"),
    # PAR-I06: organigrama y encargos; se controlan por rol
    ("GET", "/api/v1/organizacion/organigrama"),
    ("POST", "/api/v1/organizacion/unidades"),
    ("PUT", "/api/v1/organizacion/unidades/{id_unidad}"),
    ("POST", "/api/v1/organizacion/cargos"),
    ("PUT", "/api/v1/organizacion/cargos/{id_cargo}"),
    ("POST", "/api/v1/organizacion/ocupaciones"),
    ("PATCH", "/api/v1/organizacion/ocupaciones/{id_ocupacion}"),
    ("GET", "/api/v1/organizacion/encargos"),
    ("POST", "/api/v1/organizacion/encargos"),
    ("POST", "/api/v1/organizacion/encargos/{id_encargo}/revocar"),
    ("GET", "/api/v1/organizacion/encargos/avisos"),
    ("GET", "/api/v1/organizacion/encargos/mios-vigentes"),
    # GOB-I01: órganos de gobierno; se controlan por rol
    ("GET", "/api/v1/organizacion/gobierno"),
    ("POST", "/api/v1/organizacion/gobierno/organos"),
    ("POST", "/api/v1/organizacion/gobierno/miembros"),
    ("POST", "/api/v1/organizacion/gobierno/miembros/{id_miembro}/registro"),
    ("POST", "/api/v1/organizacion/gobierno/miembros/{id_miembro}/cese"),
    ("POST", "/api/v1/organizacion/gobierno/miembros/{id_miembro}/anulacion"),
    ("POST", "/api/v1/organizacion/gobierno/miembros/{id_miembro}/dignidades"),
    ("POST", "/api/v1/organizacion/gobierno/dignidades/{id_dignidad}/cese"),
    ("GET", "/api/v1/organizacion/gobierno/comites"),
    ("POST", "/api/v1/organizacion/gobierno/comites"),
    ("POST", "/api/v1/organizacion/gobierno/comites/{id_comite}/integrantes"),
    ("POST", "/api/v1/organizacion/gobierno/integrantes/{id_integrante}/cese"),
    ("POST", "/api/v1/organizacion/gobierno/integrantes/{id_integrante}/anulacion"),
    ("GET", "/api/v1/organizacion/gobierno/personal"),
    (
        "GET",
        "/api/v1/organizacion/gobierno/impedimentos",
    ),
    (
        "GET",
        "/api/v1/organizacion/gobierno/{tipo}/{id_persona}/expediente",
    ),
    (
        "POST",
        "/api/v1/organizacion/gobierno/{tipo}/{id_persona}/declaraciones",
    ),
    (
        "POST",
        "/api/v1/organizacion/gobierno/{tipo}/{id_persona}/parentescos",
    ),
    (
        "POST",
        "/api/v1/organizacion/gobierno/parentescos/{id_parentesco}/anulacion",
    ),
    (
        "POST",
        "/api/v1/organizacion/gobierno/{tipo}/{id_persona}/documentos",
    ),
    (
        "POST",
        "/api/v1/organizacion/gobierno/documentos/{id_documento}/anulacion",
    ),
    (
        "GET",
        "/api/v1/organizacion/gobierno/documentos/{id_documento}/contenido",
    ),
)

AMBITOS = (
    "/api/v1/clientes",
    "/api/v1/cuentas",
    "/api/v1/tarjetas",
    "/api/v1/agencias",
    "/api/v1/organizacion",
    "/api/v1/productos",
    "/api/v1/catalogos",
    "/api/v1/contabilidad",
    "/api/v1/parametros",
    "/api/v1/usuarios",
)


def _patron(ruta: str) -> re.Pattern[str]:
    partes = re.split(r"(\{[^}]+\})", ruta)
    return re.compile(
        "".join(
            "[^/]+" if parte.startswith("{") else re.escape(parte) for parte in partes
        )
    )


CLASIFICACION = tuple(
    (metodo, _patron(ruta), seccion)
    for metodo, ruta, seccion in sorted(
        [
            (metodo, ruta, seccion)
            for seccion, rutas in RUTAS_POR_SECCION.items()
            for metodo, ruta in rutas
        ]
        + [(metodo, ruta, "") for metodo, ruta in COMPARTIDAS + FUERA_DEL_EDITOR],
        key=lambda fila: fila[1].count("{"),
    )
)


def seccion_api(metodo: str, ruta: str) -> str | None:
    """Vacío = excepción explícita; None = no clasificada."""
    return next(
        (
            seccion
            for verbo, patron, seccion in CLASIFICACION
            if verbo == metodo and patron.fullmatch(ruta)
        ),
        None,
    )


def verificar_seccion(request: Request, usuario: Usuario) -> None:
    if not get_settings().editor_accesos_activo:
        return
    seccion = seccion_api(request.method, request.url.path)
    if seccion is None:
        if any(
            request.url.path == prefijo or request.url.path.startswith(prefijo + "/")
            for prefijo in AMBITOS
        ):
            raise problema(
                503,
                "RUTA_SIN_CLASIFICAR",
                "Esta operación necesita revisión de su acceso de sección.",
            )
        return
    if not seccion:
        return
    accesos = getattr(request.state, "accesos_secciones", None)
    if accesos is None:
        accesos = efectivos(usuario)
        request.state.accesos_secciones = accesos
    if RUTAS_SECCION[seccion] not in accesos.habilitadas:
        raise problema(
            403,
            "ACCESO_SECCION_RETIRADO",
            "El acceso a esta sección no está habilitado para su usuario.",
        )
