"""Administración de catálogos: ADMIN edita y activa o desactiva; ADMIN y ASESOR consultan.
Los catálogos comunes a todas las cooperativas (`comun`) solo los escribe un ADMIN que
además sea administrador de plataforma.

Cada catálogo declara sus campos aquí (una sola fuente: el frontend dibuja la tabla y el
formulario con esta descripción). Los campos que cambian reglas de negocio quedan de solo
lectura: valor y tipo de una denominación, naturaleza de un movimiento de caja, requisitos
de seguridad de un canal y la categoría de un antecedente (la regla C-08 depende de ella).
Nada se borra: la baja es por Estado. Fuera de aquí: agencias, productos y plan de cuentas,
que tienen su propia pantalla. Los catálogos con ámbito "productos" (tipos de productos,
tasas, comisiones y recargos, seguros, sistemas de amortización, redes y BIN) se
administran desde la pestaña de cada producto; Catálogos guarda los datos externos.

El SQL de cada catálogo es fijo (sin armar nombres de tabla o columna con texto).
"""

import json
import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.catalogos import (
    clases_documento_cliente,
    repository,
    tipos_direccion,
    vigencia_ubicaciones,
    vigencias,
)
from app.modules.catalogos.confirmacion import (
    CATALOGOS_CON_APROBACION,
    CATALOGOS_CON_CONFIRMACION,
)
from app.modules.parametros.funciones import funcion_pendiente
from app.modules.parametros.service import hoy

# numero: >= 0 con hasta 6 decimales (valor de comisión o seguro; en % si es Porcentaje)
# opcion: uno de `opciones` (p. ej. Billete o Moneda)
TipoCampo = Literal[
    "texto", "entero", "dinero", "porcentaje", "numero", "booleano", "fecha", "opcion"
]
_SIN_CONTROL = re.compile(r"^[^\x00-\x1f\x7f]+$")
_MAX_DINERO = Decimal("9999999999999999.99")


@dataclass(frozen=True)
class Campo:
    nombre: str  # camelCase, igual en la respuesta y en el PATCH
    etiqueta: str
    tipo: TipoCampo = "texto"
    editable: bool = False
    nulo: bool = False
    maximo: int | None = None  # largo del texto o valor máximo del número
    minimo: int | None = None
    opciones: tuple[str, ...] = ()
    patron: str | None = None  # formato del texto (códigos); se guarda en mayúsculas
    # Opciones que salen de la base al armar el descriptor (p. ej. "canales")
    opciones_de: str | None = None


@dataclass(frozen=True)
class Catalogo:
    clave: str
    nombre: str
    descripcion: str
    tabla: str
    campos: tuple[Campo, ...]
    listar: str
    actualizar: str
    # Tasas de interés: además se crean desde POST /catalogos/tasas-interes
    permite_crear: bool = False
    id_texto: bool = False  # Países usan su código ISO como id
    # "productos": se administra en la pestaña de cada producto (no en Catálogos, que
    # guarda solo datos externos a la organización)
    ambito: Literal["general", "productos", "cajas"] = "general"
    # Tabla del grupo multientidad «Común»: la comparten todas las cooperativas
    comun: bool = False
    estado_editable: bool = True
    bloquear_vigencia: str | None = None
    editables: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "editables", frozenset(c.nombre for c in self.campos if c.editable)
        )


CATALOGOS: dict[str, Catalogo] = {
    c.clave: c
    for c in (
        Catalogo(
            clave="tipos-relacion-cliente",
            nombre="Tipos de relación de clientes",
            descripcion="Vigencia para registrar nuevos vínculos. Conserva las relaciones ya registradas.",
            tabla="Catalogo.TipoRelacionCliente",
            comun=True,
            id_texto=True,
            estado_editable=False,
            campos=(Campo("codigo", "Código"), Campo("nombre", "Nombre")),
            listar="""
                SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado
                FROM Catalogo.TipoRelacionCliente ORDER BY Nombre, Codigo
            """,
            actualizar="",
        ),
        Catalogo(
            clave="motivos-estado-cuenta",
            nombre="Motivos de estado de cuentas",
            descripcion="Vigencia de motivos para operaciones nuevas. Conserva el historial.",
            tabla="Catalogo.MotivoEstadoCuenta",
            comun=True,
            id_texto=True,
            estado_editable=False,
            campos=(Campo("codigo", "Código"), Campo("nombre", "Nombre")),
            listar="""
                SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado
                FROM Catalogo.MotivoEstadoCuenta ORDER BY Nombre, Codigo
            """,
            actualizar="",
        ),
        Catalogo(
            clave="motivos-estado-tarjeta",
            nombre="Motivos de estado de tarjetas",
            descripcion="Vigencia de motivos para operaciones nuevas. Conserva el historial.",
            tabla="Catalogo.MotivoEstadoTarjeta",
            comun=True,
            id_texto=True,
            estado_editable=False,
            campos=(Campo("codigo", "Código"), Campo("nombre", "Nombre")),
            listar="""
                SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado
                FROM Catalogo.MotivoEstadoTarjeta ORDER BY Nombre, Codigo
            """,
            actualizar="",
        ),
        Catalogo(
            clave="tipos-retencion",
            nombre="Tipos de retención",
            descripcion="Vigencia de los tipos disponibles para una retención nueva.",
            tabla="Catalogo.TipoRetencion",
            id_texto=True,
            comun=True,
            estado_editable=False,
            campos=(Campo("codigo", "Código"), Campo("nombre", "Nombre")),
            listar="""
                SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado
                FROM Catalogo.TipoRetencion ORDER BY Nombre, Codigo
            """,
            actualizar="",
        ),
        Catalogo(
            clave="motivos-bloqueo-cuenta",
            nombre="Motivos de bloqueo de cuenta",
            descripcion="Motivos disponibles al bloquear una cuenta. El historial conserva el motivo registrado.",
            tabla="Catalogo.MotivoBloqueoCuenta",
            comun=True,
            id_texto=True,
            campos=(Campo("codigo", "Código"), Campo("nombre", "Nombre")),
            listar="""
                SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado
                FROM Catalogo.MotivoBloqueoCuenta ORDER BY Nombre,Codigo
            """,
            actualizar="""
                UPDATE Catalogo.MotivoBloqueoCuenta
                SET Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE Codigo=:id
            """,
        ),
        Catalogo(
            clave="motivos-rechazo-interbancario",
            nombre="Motivos de rechazo interbancario",
            descripcion="Motivos disponibles para resultados nuevos de órdenes interbancarias.",
            tabla="Catalogo.InterbancariaMotivoRechazo",
            comun=True,
            id_texto=True,
            campos=(Campo("codigo", "Código"), Campo("descripcion", "Descripción")),
            listar="""
                SELECT Codigo AS id,Codigo AS codigo,Descripcion AS descripcion,
                       CASE WHEN Activo=1 THEN 'A' ELSE 'I' END AS estado
                FROM Catalogo.InterbancariaMotivoRechazo ORDER BY Codigo
            """,
            actualizar="""
                UPDATE Catalogo.InterbancariaMotivoRechazo
                SET Activo = CASE WHEN :c_estado = 1 THEN IIF(:estado='A',1,0) ELSE Activo END
                WHERE Codigo=:id
            """,
        ),
        Catalogo(
            clave="instituciones-financieras",
            nombre="Instituciones financieras",
            descripcion="Vigencia para nuevas órdenes. Las órdenes ya registradas conservan la institución asignada.",
            tabla="Catalogo.InstitucionFinanciera",
            comun=True,
            campos=(Campo("codigo", "Código"), Campo("nombre", "Institución")),
            listar="""
                SELECT CAST(IdInstitucion AS varchar(10)) AS id, Codigo AS codigo, Nombre AS nombre,
                       CASE WHEN Activa=1 THEN 'A' ELSE 'I' END AS estado
                FROM Catalogo.InstitucionFinanciera ORDER BY Nombre,IdInstitucion
            """,
            actualizar="""
                UPDATE Catalogo.InstitucionFinanciera
                SET Activa = CASE WHEN :c_estado = 1 THEN IIF(:estado='A',1,0) ELSE Activa END
                WHERE IdInstitucion=TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="tasas-interes",
            nombre="Tasas de interés",
            descripcion=(
                "Tasas de crédito, ahorro y tarjeta, con rango de monto y vigencia. "
                "Se vinculan a productos y subproductos desde Productos."
            ),
            tabla="Credito.TasaInteres",
            permite_crear=True,
            ambito="productos",
            campos=(
                Campo("tipoTasa", "Tipo de tasa"),
                Campo("nombreTipoCredito", "Tipo de crédito"),
                Campo("tasaNominalAnual", "Tasa anual", "porcentaje", True),
                Campo("recargoMoraSobreTasa", "Recargo por mora", "porcentaje", True),
                Campo("montoMinimo", "Monto mínimo", "dinero", True, nulo=True),
                Campo("montoMaximo", "Monto máximo", "dinero", True, nulo=True),
                Campo(
                    "plazoMaximoMeses",
                    "Plazo máximo (meses)",
                    "entero",
                    True,
                    nulo=True,
                    maximo=600,
                    minimo=1,
                ),
                Campo("vigenciaDesde", "Vigente desde", "fecha"),
                Campo("vigenciaHasta", "Vigente hasta", "fecha", True, nulo=True),
            ),
            listar="""
                SELECT CAST(t.IdTasaInteres AS varchar(10)) AS id, t.Estado AS estado,
                       t.TipoTasa AS tipoTasa,
                       t.IdTipoCredito AS idTipoCredito, tc.Nombre AS nombreTipoCredito,
                       t.TasaNominalAnual AS tasaNominalAnual,
                       t.RecargoMoraSobreTasa AS recargoMoraSobreTasa,
                       t.MontoMinimo AS montoMinimo, t.MontoMaximo AS montoMaximo,
                       t.PlazoMaximoMeses AS plazoMaximoMeses,
                       t.VigenciaDesde AS vigenciaDesde, t.VigenciaHasta AS vigenciaHasta
                FROM Credito.TasaInteres AS t
                LEFT JOIN Credito.TipoCredito AS tc ON tc.IdTipoCredito = t.IdTipoCredito
                ORDER BY t.TipoTasa, tc.Nombre, t.VigenciaDesde DESC, t.MontoMinimo
            """,
            actualizar="""
                UPDATE Credito.TasaInteres SET
                    TasaNominalAnual = CASE WHEN :c_tasaNominalAnual = 1
                        THEN :tasaNominalAnual ELSE TasaNominalAnual END,
                    RecargoMoraSobreTasa = CASE WHEN :c_recargoMoraSobreTasa = 1
                        THEN :recargoMoraSobreTasa ELSE RecargoMoraSobreTasa END,
                    MontoMinimo = CASE WHEN :c_montoMinimo = 1
                        THEN :montoMinimo ELSE MontoMinimo END,
                    MontoMaximo = CASE WHEN :c_montoMaximo = 1
                        THEN :montoMaximo ELSE MontoMaximo END,
                    PlazoMaximoMeses = CASE WHEN :c_plazoMaximoMeses = 1
                        THEN :plazoMaximoMeses ELSE PlazoMaximoMeses END,
                    VigenciaHasta = CASE WHEN :c_vigenciaHasta = 1
                        THEN :vigenciaHasta ELSE VigenciaHasta END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdTasaInteres = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="comisiones",
            nombre="Comisiones y recargos",
            descripcion=(
                "Cobros por canal (fijos o en %). Se vinculan a productos y subproductos; "
                "un subproducto puede quedar exonerado."
            ),
            tabla="Transacciones.Comisiones",
            ambito="productos",
            campos=(
                Campo("codigo", "Código"),
                Campo("grupo", "Producto"),
                Campo("naturaleza", "Naturaleza"),
                Campo("tipoComision", "Tipo"),
                Campo("tipoCalculo", "Cálculo"),
                Campo("valor", "Valor", "numero", minimo=0),
                # E3-05: la categoría del servicio (norma de servicios financieros) fija
                # la cuenta de ingreso; el máximo es el cargo autorizado por la Junta.
                Campo(
                    "categoria",
                    "Categoría del servicio",
                    "opcion",
                    editable=True,
                    opciones=(
                        "BASICO",
                        "CARGO_MAXIMO",
                        "DIFERENCIADO",
                        "ENTRE_ENTIDADES",
                    ),
                ),
                Campo(
                    "valorMaximo",
                    "Cargo máximo autorizado",
                    "numero",
                    editable=True,
                    nulo=True,
                    minimo=0,
                ),
                Campo("cuentaIngreso", "Cuenta de ingreso"),
                Campo("nombreCanal", "Canal"),
                Campo("descripcion", "Descripción", editable=True, maximo=250),
                Campo("vigenciaDesde", "Vigente desde", "fecha"),
                Campo("vigenciaHasta", "Vigente hasta", "fecha", nulo=True),
            ),
            listar="""
                SELECT CAST(c.IdComision AS varchar(10)) AS id, c.Estado AS estado,
                       c.CodigoComision AS codigo, g.Codigo AS grupo,
                       c.Naturaleza AS naturaleza, c.TipoComision AS tipoComision,
                       c.TipoCalculo AS tipoCalculo, v.Valor AS valor,
                       c.Categoria AS categoria, c.ValorMaximo AS valorMaximo,
                       cc.CodigoCuenta AS cuentaIngreso,
                       ca.NombreCanal AS nombreCanal, c.Descripcion AS descripcion,
                       v.VigenciaDesde AS vigenciaDesde, v.VigenciaHasta AS vigenciaHasta
                FROM Transacciones.Comisiones AS c
                JOIN Transacciones.vw_ComisionValorPresentacion AS v ON v.IdComision = c.IdComision
                JOIN Canal.Canal AS ca ON ca.IdCanal = c.IdCanal
                LEFT JOIN Contabilidad.CuentasContables AS cc ON cc.IdCuentaContable = c.IdCuentaContableIngreso
                LEFT JOIN ProductosFinancieros.GrupoProducto AS g ON g.IdGrupoProducto = c.IdGrupoProducto
                ORDER BY c.Naturaleza, c.TipoComision, c.CodigoComision
            """,
            actualizar="""
                UPDATE Transacciones.Comisiones SET
                    Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
                    Categoria = CASE WHEN :c_categoria = 1 THEN :categoria ELSE Categoria END,
                    ValorMaximo = CASE WHEN :c_valorMaximo = 1 THEN :valorMaximo ELSE ValorMaximo END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdComision = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="seguros",
            nombre="Seguros",
            descripcion="Seguros (fijos o en %) que se vinculan a productos y subproductos.",
            tabla="Credito.Seguro",
            ambito="productos",
            campos=(
                Campo("codigo", "Código"),
                Campo("grupo", "Producto"),
                Campo("nombre", "Nombre", editable=True, maximo=60),
                Campo(
                    "aseguradora", "Aseguradora", editable=True, nulo=True, maximo=100
                ),
                Campo("tipoCalculo", "Cálculo"),
                Campo("valor", "Valor", "numero", True, minimo=0),
                Campo("vigenciaDesde", "Vigente desde", "fecha"),
                Campo("vigenciaHasta", "Vigente hasta", "fecha", True, nulo=True),
            ),
            listar="""
                SELECT CAST(s.IdSeguro AS varchar(10)) AS id, s.Estado AS estado,
                       s.CodigoSeguro AS codigo, g.Codigo AS grupo, s.Nombre AS nombre,
                       s.Aseguradora AS aseguradora, s.TipoCalculo AS tipoCalculo,
                       s.Valor AS valor, s.VigenciaDesde AS vigenciaDesde,
                       s.VigenciaHasta AS vigenciaHasta
                FROM Credito.Seguro AS s
                LEFT JOIN ProductosFinancieros.GrupoProducto AS g ON g.IdGrupoProducto = s.IdGrupoProducto
                ORDER BY s.Nombre
            """,
            actualizar="""
                UPDATE Credito.Seguro SET
                    Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
                    Aseguradora = CASE WHEN :c_aseguradora = 1 THEN :aseguradora ELSE Aseguradora END,
                    Valor = CASE WHEN :c_valor = 1 THEN :valor ELSE Valor END,
                    VigenciaHasta = CASE WHEN :c_vigenciaHasta = 1
                        THEN :vigenciaHasta ELSE VigenciaHasta END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdSeguro = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="sistemas-amortizacion",
            nombre="Sistemas de amortización",
            descripcion="Tablas de amortización que puede ofrecer un subproducto de crédito.",
            tabla="Catalogo.SistemaAmortizacion",
            comun=True,
            id_texto=True,
            ambito="productos",
            campos=(
                Campo("codigo", "Código"),
                Campo("nombre", "Nombre", editable=True, maximo=60),
                Campo("descripcion", "Descripción", editable=True, maximo=250),
            ),
            listar="""
                SELECT Codigo AS id, Estado AS estado, Codigo AS codigo, Nombre AS nombre,
                       Descripcion AS descripcion
                FROM Catalogo.SistemaAmortizacion
                ORDER BY Nombre
            """,
            actualizar="""
                UPDATE Catalogo.SistemaAmortizacion SET
                    Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
                    Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE Codigo = :id
            """,
        ),
        Catalogo(
            clave="redes",
            nombre="Redes de tarjeta",
            descripcion="Visa, Mastercard… y los requisitos para emitir una tarjeta de la red.",
            tabla="ProductosFinancieros.Red",
            ambito="productos",
            campos=(
                Campo("codigo", "Código"),
                Campo("nombre", "Nombre", editable=True, maximo=60),
                Campo(
                    "descripcion", "Descripción", editable=True, nulo=True, maximo=250
                ),
                Campo(
                    "ingresoMinimo",
                    "Ingreso mínimo",
                    "dinero",
                    True,
                    nulo=True,
                    minimo=0,
                ),
                Campo(
                    "edadMinima",
                    "Edad mínima",
                    "entero",
                    True,
                    nulo=True,
                    minimo=16,
                    maximo=99,
                ),
                Campo(
                    "requiereCuentaActiva", "Requiere cuenta activa", "booleano", True
                ),
            ),
            listar="""
                SELECT CAST(IdRed AS varchar(10)) AS id, Estado AS estado, CodigoRed AS codigo,
                       Nombre AS nombre, Descripcion AS descripcion,
                       IngresoMinimo AS ingresoMinimo, EdadMinima AS edadMinima,
                       RequiereCuentaActiva AS requiereCuentaActiva
                FROM ProductosFinancieros.Red
                ORDER BY Nombre
            """,
            actualizar="""
                UPDATE ProductosFinancieros.Red SET
                    Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
                    Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
                    IngresoMinimo = CASE WHEN :c_ingresoMinimo = 1
                        THEN :ingresoMinimo ELSE IngresoMinimo END,
                    EdadMinima = CASE WHEN :c_edadMinima = 1 THEN :edadMinima ELSE EdadMinima END,
                    RequiereCuentaActiva = CASE WHEN :c_requiereCuentaActiva = 1
                        THEN :requiereCuentaActiva ELSE RequiereCuentaActiva END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdRed = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="grupos-producto",
            nombre="Tipos de productos",
            descripcion=(
                "Productos de primer nivel (Cuentas, Tarjetas, Créditos, Inversiones). "
                "Cada uno es una pestaña en Productos; la naturaleza fija sus reglas."
            ),
            tabla="ProductosFinancieros.GrupoProducto",
            ambito="productos",
            campos=(
                Campo("codigo", "Código"),
                Campo("nombre", "Nombre", editable=True, maximo=60),
                Campo("naturaleza", "Naturaleza"),
                Campo(
                    "descripcion", "Descripción", editable=True, nulo=True, maximo=250
                ),
                Campo("orden", "Orden", "entero", True, minimo=1, maximo=999),
            ),
            listar="""
                SELECT CAST(IdGrupoProducto AS varchar(10)) AS id, Estado AS estado,
                       Codigo AS codigo, Nombre AS nombre, Naturaleza AS naturaleza,
                       Descripcion AS descripcion, Orden AS orden
                FROM ProductosFinancieros.GrupoProducto
                ORDER BY Orden, Nombre
            """,
            actualizar="""
                UPDATE ProductosFinancieros.GrupoProducto SET
                    Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
                    Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
                    Orden = CASE WHEN :c_orden = 1 THEN :orden ELSE Orden END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdGrupoProducto = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="segmentos-credito",
            nombre="Segmentos de crédito",
            descripcion=(
                "Segmentos SEPS que puede tener un producto de crédito. La cartera contable "
                "fija sus cuentas y no cambia después de crearlo."
            ),
            tabla="Credito.SegmentoCredito",
            comun=True,
            ambito="productos",
            id_texto=True,
            campos=(
                Campo("codigo", "Código"),
                Campo("nombre", "Nombre", editable=True, maximo=60),
                Campo("grupo", "Grupo"),
                Campo("segmentoContable", "Cartera contable"),
                Campo("orden", "Orden", "entero", True, minimo=1, maximo=999),
            ),
            listar="""
                SELECT Codigo AS id, Estado AS estado, Codigo AS codigo, Nombre AS nombre,
                       Grupo AS grupo, SegmentoContable AS segmentoContable, Orden AS orden
                FROM Credito.SegmentoCredito
                ORDER BY Orden, Codigo
            """,
            actualizar="""
                UPDATE Credito.SegmentoCredito SET
                    Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
                    Orden = CASE WHEN :c_orden = 1 THEN :orden ELSE Orden END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE Codigo = :id
            """,
        ),
        Catalogo(
            clave="bines",
            nombre="BIN de tarjetas",
            descripcion=(
                "Primeros dígitos del número de tarjeta que asigna la red. Cada modelo "
                "comercial de tarjeta usa uno."
            ),
            tabla="Tarjeta.BIN",
            ambito="productos",
            campos=(
                Campo("codigo", "BIN"),
                Campo("red", "Red"),
                Campo("fechaRegistro", "Registrado", "fecha"),
            ),
            listar="""
                SELECT CAST(b.IdBIN AS varchar(10)) AS id, b.Estado AS estado,
                       b.CodigoBIN AS codigo, r.CodigoRed AS red,
                       CAST(b.FechaRegistro AS date) AS fechaRegistro
                FROM Tarjeta.BIN AS b
                JOIN ProductosFinancieros.Red AS r ON r.IdRed = b.IdRed
                ORDER BY r.CodigoRed, b.CodigoBIN
            """,
            actualizar="""
                UPDATE Tarjeta.BIN SET
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdBIN = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="canales",
            nombre="Canales",
            descripcion="Ventanilla, cajero, banca web… Sus requisitos de seguridad no se editan aquí.",
            tabla="Canal.Canal",
            comun=True,
            campos=(
                Campo("codigo", "Código"),
                Campo("nombre", "Nombre", editable=True, maximo=50),
                Campo("descripcion", "Descripción", editable=True, maximo=200),
                Campo("modo", "Modo"),
                Campo("requiereTarjeta", "Requiere tarjeta", "booleano"),
                Campo("requierePin", "Requiere PIN", "booleano"),
            ),
            listar="""
                SELECT CAST(IdCanal AS varchar(10)) AS id, Estado AS estado, CodigoCanal AS codigo,
                       NombreCanal AS nombre, Descripcion AS descripcion,
                       ModoDigitalPresencial AS modo, RequiereTarjeta AS requiereTarjeta,
                       RequierePin AS requierePin
                FROM Canal.Canal
                ORDER BY NombreCanal
            """,
            actualizar="""
                UPDATE Canal.Canal SET
                    NombreCanal = CASE WHEN :c_nombre = 1 THEN :nombre ELSE NombreCanal END,
                    Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdCanal = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="denominaciones",
            nombre="Denominaciones",
            descripcion="Billetes y monedas que se cuentan en caja y bóveda.",
            tabla="Catalogo.Denominacion",
            comun=True,
            campos=(
                Campo("tipoPieza", "Tipo"),
                Campo("valor", "Valor", "dinero"),
                Campo("descripcion", "Descripción", editable=True, maximo=50),
            ),
            listar="""
                SELECT CAST(IdDenominacion AS varchar(10)) AS id, Estado AS estado,
                       TipoPieza AS tipoPieza, Valor AS valor, Descripcion AS descripcion
                FROM Catalogo.Denominacion
                ORDER BY CASE TipoPieza WHEN 'Billete' THEN 0 ELSE 1 END, Valor DESC
            """,
            actualizar="""
                UPDATE Catalogo.Denominacion SET
                    Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdDenominacion = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="tipos-movimiento-caja",
            nombre="Tipos de movimiento de caja",
            descripcion="Motivos de ingreso y egreso de efectivo. La naturaleza no se edita.",
            tabla="Caja.TipoMovimientoCaja",
            comun=True,
            # Dato interno de caja: se administra en Tesorería, no en Catálogos
            ambito="cajas",
            campos=(
                Campo("codigo", "Código"),
                Campo("descripcion", "Descripción", editable=True, maximo=150),
                Campo("naturaleza", "Naturaleza"),
            ),
            listar="""
                SELECT CAST(IdTipoMovimientoCaja AS varchar(10)) AS id, Estado AS estado,
                       Codigo AS codigo, Descripcion AS descripcion,
                       CASE Naturaleza WHEN 'I' THEN 'Ingreso' ELSE 'Egreso' END AS naturaleza
                FROM Caja.TipoMovimientoCaja
                ORDER BY Naturaleza, Codigo
            """,
            actualizar="""
                UPDATE Caja.TipoMovimientoCaja SET
                    Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdTipoMovimientoCaja = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="actividades-economicas",
            nombre="Actividades económicas",
            descripcion=(
                "Clasificación CIIU: secciones (A-U) y sus divisiones (01-99). El cliente se "
                "registra con una división."
            ),
            tabla="Catalogo.ActividadEconomica",
            comun=True,
            campos=(
                Campo("codigoCiiu", "Código CIIU"),
                Campo("nivel", "Nivel"),
                Campo("seccion", "Sección"),
                Campo("descripcion", "Descripción", editable=True, maximo=200),
                Campo("versionCiiu", "Versión"),
                Campo("vigenciaDesde", "Vigente desde"),
                Campo("vigenciaHasta", "Vigente hasta"),
            ),
            # Sección primero y sus divisiones debajo; las anteriores sin código al final
            listar="""
                SELECT CAST(a.IdActividadEconomica AS varchar(10)) AS id, a.Estado AS estado,
                       a.CodigoCIIU AS codigoCiiu,
                       CASE a.Nivel WHEN 1 THEN 'Sección' WHEN 2 THEN 'División'
                            ELSE 'Anterior' END AS nivel,
                       COALESCE(s.CodigoCIIU + ' · ' + s.Descripcion,
                                a.CodigoCIIU + ' · ' + a.Descripcion, a.AreaActividad) AS seccion,
                       a.Descripcion AS descripcion, a.VersionCIIU AS versionCiiu,
                       CONVERT(varchar(10),NULLIF(a.VigenciaDesde,CONVERT(date,'00010101',112)),23) AS vigenciaDesde,
                       CONVERT(varchar(10),a.VigenciaHasta,23) AS vigenciaHasta
                FROM Catalogo.ActividadEconomica AS a
                LEFT JOIN Catalogo.ActividadEconomica AS s
                    ON s.IdActividadEconomica = a.IdActividadPadre
                ORDER BY CASE WHEN a.Nivel IS NULL THEN 1 ELSE 0 END,
                         COALESCE(s.CodigoCIIU, a.CodigoCIIU), a.Nivel, a.CodigoCIIU
            """,
            actualizar="""
                UPDATE Catalogo.ActividadEconomica SET
                    Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdActividadEconomica = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="tipos-antecedente",
            nombre="Tipos de antecedente",
            descripcion=(
                "Delitos del COIP que se revisan al vincular un cliente. Crítico impide la "
                "vinculación; Alto la deja pendiente de la revisión del supervisor. La "
                "categoría no se edita."
            ),
            tabla="Catalogo.TipoAntecedente",
            comun=True,
            campos=(
                Campo(
                    "grupoCoip", "Grupo del COIP", editable=True, nulo=True, maximo=200
                ),
                Campo("nombre", "Nombre", editable=True, maximo=150),
                Campo("categoria", "Categoría"),
                # Sale de la categoría: solo un delito Crítico impide la vinculación
                Campo("puedeImpedirVinculacion", "Impide la vinculación", "booleano"),
            ),
            # Esta tabla guarda Activo/Inactivo: se normaliza a A/I
            listar="""
                SELECT CAST(IdTipoAntecedente AS varchar(10)) AS id,
                       CASE Estado WHEN 'Activo' THEN 'A' ELSE 'I' END AS estado,
                       GrupoCOIP AS grupoCoip, Nombre AS nombre, Categoria AS categoria,
                       PuedeImpedirVinculacion AS puedeImpedirVinculacion
                FROM Catalogo.TipoAntecedente
                ORDER BY CASE WHEN GrupoCOIP IS NULL THEN 1 ELSE 0 END, GrupoCOIP, Nombre
            """,
            actualizar="""
                UPDATE Catalogo.TipoAntecedente SET
                    Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
                    GrupoCOIP = CASE WHEN :c_grupoCoip = 1 THEN :grupoCoip ELSE GrupoCOIP END,
                    Estado = CASE WHEN :c_estado = 1
                        THEN CASE :estado WHEN 'A' THEN 'Activo' ELSE 'Inactivo' END
                        ELSE Estado END
                WHERE IdTipoAntecedente = TRY_CAST(:id AS int)
            """,
        ),
        Catalogo(
            clave="tipos-direccion",
            nombre="Tipos de dirección",
            descripcion="Tipos de ubicación del cliente. Retirar un tipo conserva las direcciones existentes.",
            tabla="Catalogo.TipoDireccion",
            comun=True,
            id_texto=True,
            campos=(
                Campo("codigo", "Código"),
                Campo("nombre", "Nombre", editable=True, maximo=60),
            ),
            listar="""
                SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado
                FROM Catalogo.TipoDireccion ORDER BY Nombre
            """,
            actualizar="""
                UPDATE Catalogo.TipoDireccion SET
                    Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE Codigo = :id
            """,
        ),
        Catalogo(
            clave="clases-documento-cliente",
            nombre="Clases de documento de cliente",
            descripcion="Vigencia de clases opcionales para nuevas cargas. Los respaldos exigidos conservan sus reglas.",
            tabla=clases_documento_cliente.TABLA,
            comun=True,
            estado_editable=False,
            id_texto=True,
            campos=(
                Campo("codigo", "Código"),
                Campo("nombre", "Nombre"),
                Campo(
                    "obligatorioNatural", "Obligatorio para persona natural", "booleano"
                ),
                Campo(
                    "obligatorioJuridico",
                    "Obligatorio para persona jurídica",
                    "booleano",
                ),
            ),
            listar="""
                SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado,
                       ObligatorioNatural AS obligatorioNatural,ObligatorioJuridico AS obligatorioJuridico
                FROM Catalogo.ClaseDocumentoCliente ORDER BY Nombre
            """,
            actualizar="",
        ),
        Catalogo(
            clave="paises",
            nombre="Países",
            descripcion="Nacionalidad y país de residencia de los clientes (ISO 3166-1).",
            tabla="Catalogo.Paises",
            comun=True,
            id_texto=True,
            campos=(
                Campo("codigoPais", "Código"),
                Campo("codigoNumerico", "Código numérico"),
                Campo("nombrePais", "Nombre", editable=True, maximo=100),
            ),
            listar="""
                SELECT CodigoPais AS id, Estado AS estado, CodigoPais AS codigoPais,
                       CodigoNumerico AS codigoNumerico, NombrePais AS nombrePais
                FROM Catalogo.Paises
                ORDER BY NombrePais
            """,
            actualizar="""
                UPDATE Catalogo.Paises SET
                    NombrePais = CASE WHEN :c_nombrePais = 1 THEN :nombrePais ELSE NombrePais END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE CodigoPais = :id
            """,
        ),
        Catalogo(
            clave="ciudades",
            nombre="Ciudades",
            descripcion="Ciudades y provincias de direcciones y agencias.",
            tabla="Catalogo.Ciudad",
            comun=True,
            campos=(
                Campo("codigoPais", "País"),
                Campo("provincia", "Provincia", editable=True, maximo=80),
                Campo("nombre", "Nombre", editable=True, maximo=80),
            ),
            listar="""
                SELECT CAST(IdCiudad AS varchar(10)) AS id, Estado AS estado,
                       CodigoPais AS codigoPais, Provincia AS provincia, Nombre AS nombre
                FROM Catalogo.Ciudad
                ORDER BY CodigoPais, Provincia, Nombre
            """,
            actualizar="""
                UPDATE Catalogo.Ciudad SET
                    Provincia = CASE WHEN :c_provincia = 1 THEN :provincia ELSE Provincia END,
                    Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
                    Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END
                WHERE IdCiudad = TRY_CAST(:id AS int)
            """,
        ),
    )
}


_CAMPOS_VIGENCIA = (
    Campo("vigenciaDesde", "Vigente desde", "fecha", editable=True, nulo=True),
    Campo("vigenciaHasta", "Vigente hasta", "fecha", editable=True, nulo=True),
)
_MOTIVOS_ESTADO_VIGENCIA = {
    "motivos-estado-cuenta": replace(
        CATALOGOS["motivos-estado-cuenta"],
        campos=(*CATALOGOS["motivos-estado-cuenta"].campos, *_CAMPOS_VIGENCIA),
        listar="""
            SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado,
                   VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
            FROM Catalogo.MotivoEstadoCuenta ORDER BY Nombre, Codigo
        """,
        actualizar="""
            UPDATE Catalogo.MotivoEstadoCuenta
            SET VigenciaDesde=CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
                VigenciaHasta=CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
            WHERE Codigo=:id
        """,
        bloquear_vigencia="""
            SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado,
                   VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
            FROM Catalogo.MotivoEstadoCuenta WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
        """,
    ),
    "motivos-estado-tarjeta": replace(
        CATALOGOS["motivos-estado-tarjeta"],
        campos=(*CATALOGOS["motivos-estado-tarjeta"].campos, *_CAMPOS_VIGENCIA),
        listar="""
            SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado,
                   VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
            FROM Catalogo.MotivoEstadoTarjeta ORDER BY Nombre, Codigo
        """,
        actualizar="""
            UPDATE Catalogo.MotivoEstadoTarjeta
            SET VigenciaDesde=CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
                VigenciaHasta=CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
            WHERE Codigo=:id
        """,
        bloquear_vigencia="""
            SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado,
                   VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
            FROM Catalogo.MotivoEstadoTarjeta WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
        """,
    ),
}
_DENOMINACIONES_VIGENCIA = replace(
    CATALOGOS["denominaciones"],
    campos=(*CATALOGOS["denominaciones"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT CAST(IdDenominacion AS varchar(10)) AS id, Estado AS estado,
               TipoPieza AS tipoPieza, Valor AS valor, Descripcion AS descripcion,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.Denominacion
        ORDER BY CASE TipoPieza WHEN 'Billete' THEN 0 ELSE 1 END, Valor DESC
    """,
    actualizar="""
        UPDATE Catalogo.Denominacion SET
            Descripcion = CASE WHEN :c_descripcion = 1 THEN :descripcion ELSE Descripcion END,
            Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE IdDenominacion = TRY_CAST(:id AS int)
    """,
    bloquear_vigencia="""
        SELECT CAST(IdDenominacion AS varchar(10)) AS id, Estado AS estado,
               TipoPieza AS tipoPieza, Valor AS valor, Descripcion AS descripcion,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.Denominacion WITH (UPDLOCK,HOLDLOCK)
        WHERE IdDenominacion = TRY_CAST(:id AS int)
    """,
)
_TIPOS_RETENCION_VIGENCIA = replace(
    CATALOGOS["tipos-retencion"],
    campos=(*CATALOGOS["tipos-retencion"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.TipoRetencion ORDER BY Nombre, Codigo
    """,
    actualizar="""
        UPDATE Catalogo.TipoRetencion SET
            VigenciaDesde = CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE Codigo=:id
    """,
    bloquear_vigencia="""
        SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.TipoRetencion WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
    """,
)
_TIPOS_RELACION_VIGENCIA = replace(
    CATALOGOS["tipos-relacion-cliente"],
    campos=(*CATALOGOS["tipos-relacion-cliente"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.TipoRelacionCliente ORDER BY Nombre, Codigo
    """,
    actualizar="""
        UPDATE Catalogo.TipoRelacionCliente
        SET VigenciaDesde=CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta=CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE Codigo=:id
    """,
    bloquear_vigencia="""
        SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.TipoRelacionCliente WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
    """,
)
_BLOQUEO_CUENTA_VIGENCIA = replace(
    CATALOGOS["motivos-bloqueo-cuenta"],
    campos=(*CATALOGOS["motivos-bloqueo-cuenta"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.MotivoBloqueoCuenta ORDER BY Nombre,Codigo
    """,
    actualizar="""
        UPDATE Catalogo.MotivoBloqueoCuenta
        SET Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde = 1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta = 1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE Codigo=:id
    """,
    bloquear_vigencia="""
        SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.MotivoBloqueoCuenta WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
    """,
)
_RECHAZO_INTERBANCARIO_VIGENCIA = replace(
    CATALOGOS["motivos-rechazo-interbancario"],
    campos=(*CATALOGOS["motivos-rechazo-interbancario"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT Codigo AS id,Codigo AS codigo,Descripcion AS descripcion,
               CASE WHEN Activo=1 THEN 'A' ELSE 'I' END AS estado,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.InterbancariaMotivoRechazo ORDER BY Codigo
    """,
    actualizar="""
        UPDATE Catalogo.InterbancariaMotivoRechazo
        SET Activo = CASE WHEN :c_estado = 1 THEN IIF(:estado='A',1,0) ELSE Activo END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde = 1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta = 1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE Codigo=:id
    """,
    bloquear_vigencia="""
        SELECT Codigo AS id,Codigo AS codigo,Descripcion AS descripcion,
               CASE WHEN Activo=1 THEN 'A' ELSE 'I' END AS estado,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.InterbancariaMotivoRechazo WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
    """,
)
_INSTITUCIONES_VIGENCIA = replace(
    CATALOGOS["instituciones-financieras"],
    campos=(*CATALOGOS["instituciones-financieras"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT CAST(IdInstitucion AS varchar(10)) AS id, Codigo AS codigo, Nombre AS nombre,
               CASE WHEN Activa=1 THEN 'A' ELSE 'I' END AS estado,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.InstitucionFinanciera ORDER BY Nombre,IdInstitucion
    """,
    actualizar="""
        UPDATE Catalogo.InstitucionFinanciera
        SET Activa = CASE WHEN :c_estado = 1 THEN IIF(:estado='A',1,0) ELSE Activa END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde = 1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta = 1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE IdInstitucion=TRY_CAST(:id AS int)
    """,
    bloquear_vigencia="""
        SELECT CAST(IdInstitucion AS varchar(10)) AS id, Codigo AS codigo, Nombre AS nombre,
               CASE WHEN Activa=1 THEN 'A' ELSE 'I' END AS estado,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.InstitucionFinanciera WITH (UPDLOCK,HOLDLOCK)
        WHERE IdInstitucion=TRY_CAST(:id AS int)
    """,
)
_TIPOS_DIRECCION_VIGENCIA = replace(
    CATALOGOS["tipos-direccion"],
    campos=(*CATALOGOS["tipos-direccion"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.TipoDireccion ORDER BY Nombre
    """,
    actualizar="""
        UPDATE Catalogo.TipoDireccion SET
            Nombre = CASE WHEN :c_nombre=1 THEN :nombre ELSE Nombre END,
            Estado = CASE WHEN :c_estado=1 THEN :estado ELSE Estado END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE Codigo=:id
    """,
    bloquear_vigencia="""
        SELECT Codigo AS id, Codigo AS codigo, Nombre AS nombre, Estado AS estado,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.TipoDireccion WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
    """,
)

_AMORTIZACION_VIGENCIA = replace(
    CATALOGOS["sistemas-amortizacion"],
    campos=(*CATALOGOS["sistemas-amortizacion"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT Codigo AS id, Estado AS estado, Codigo AS codigo, Nombre AS nombre,
               Descripcion AS descripcion, VigenciaDesde AS vigenciaDesde,
               VigenciaHasta AS vigenciaHasta
        FROM Catalogo.SistemaAmortizacion ORDER BY Nombre
    """,
    actualizar="""
        UPDATE Catalogo.SistemaAmortizacion SET
            Nombre = CASE WHEN :c_nombre=1 THEN :nombre ELSE Nombre END,
            Descripcion = CASE WHEN :c_descripcion=1 THEN :descripcion ELSE Descripcion END,
            Estado = CASE WHEN :c_estado=1 THEN :estado ELSE Estado END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE Codigo=:id
    """,
    bloquear_vigencia="""
        SELECT Codigo AS id, Estado AS estado, Codigo AS codigo, Nombre AS nombre,
               Descripcion AS descripcion, VigenciaDesde AS vigenciaDesde,
               VigenciaHasta AS vigenciaHasta
        FROM Catalogo.SistemaAmortizacion WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
    """,
)

_CLASE_DOCUMENTO_VIGENCIA = replace(
    CATALOGOS["clases-documento-cliente"],
    campos=(*CATALOGOS["clases-documento-cliente"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado,
               ObligatorioNatural AS obligatorioNatural,ObligatorioJuridico AS obligatorioJuridico,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.ClaseDocumentoCliente ORDER BY Nombre
    """,
    actualizar="""
        UPDATE Catalogo.ClaseDocumentoCliente SET
            VigenciaDesde = CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE Codigo=:id
    """,
    bloquear_vigencia="""
        SELECT Codigo AS id,Codigo AS codigo,Nombre AS nombre,Estado AS estado,
               ObligatorioNatural AS obligatorioNatural,ObligatorioJuridico AS obligatorioJuridico,
               VigenciaDesde AS vigenciaDesde,VigenciaHasta AS vigenciaHasta
        FROM Catalogo.ClaseDocumentoCliente WITH (UPDLOCK,HOLDLOCK) WHERE Codigo=:id
    """,
)

_PAISES_VIGENCIA = replace(
    CATALOGOS["paises"],
    campos=(*CATALOGOS["paises"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT CodigoPais AS id, Estado AS estado, CodigoPais AS codigoPais,
               CodigoNumerico AS codigoNumerico, NombrePais AS nombrePais,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.Paises ORDER BY NombrePais
    """,
    actualizar="""
        UPDATE Catalogo.Paises SET
            NombrePais = CASE WHEN :c_nombrePais = 1 THEN :nombrePais ELSE NombrePais END,
            Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde = 1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta = 1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE CodigoPais=:id
    """,
    bloquear_vigencia="""
        SELECT CodigoPais AS id, Estado AS estado, CodigoPais AS codigoPais,
               CodigoNumerico AS codigoNumerico, NombrePais AS nombrePais,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.Paises WITH (UPDLOCK,HOLDLOCK) WHERE CodigoPais=:id
    """,
)
_CIUDADES_VIGENCIA = replace(
    CATALOGOS["ciudades"],
    campos=(*CATALOGOS["ciudades"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT CAST(IdCiudad AS varchar(10)) AS id, Estado AS estado,
               CodigoPais AS codigoPais, Provincia AS provincia, Nombre AS nombre,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.Ciudad ORDER BY CodigoPais, Provincia, Nombre
    """,
    actualizar="""
        UPDATE Catalogo.Ciudad SET
            Provincia = CASE WHEN :c_provincia = 1 THEN :provincia ELSE Provincia END,
            Nombre = CASE WHEN :c_nombre = 1 THEN :nombre ELSE Nombre END,
            Estado = CASE WHEN :c_estado = 1 THEN :estado ELSE Estado END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde = 1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta = 1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE IdCiudad=TRY_CAST(:id AS int)
    """,
    bloquear_vigencia="""
        SELECT CAST(IdCiudad AS varchar(10)) AS id, Estado AS estado,
               CodigoPais AS codigoPais, Provincia AS provincia, Nombre AS nombre,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.Ciudad WITH (UPDLOCK,HOLDLOCK) WHERE IdCiudad=TRY_CAST(:id AS int)
    """,
)


_ANTECEDENTES_VIGENCIA = replace(
    CATALOGOS["tipos-antecedente"],
    campos=(*CATALOGOS["tipos-antecedente"].campos, *_CAMPOS_VIGENCIA),
    listar="""
        SELECT CAST(IdTipoAntecedente AS varchar(10)) AS id,
               CASE Estado WHEN 'Activo' THEN 'A' ELSE 'I' END AS estado,
               GrupoCOIP AS grupoCoip, Nombre AS nombre, Categoria AS categoria,
               PuedeImpedirVinculacion AS puedeImpedirVinculacion,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.TipoAntecedente
        ORDER BY CASE WHEN GrupoCOIP IS NULL THEN 1 ELSE 0 END, GrupoCOIP, Nombre
    """,
    actualizar="""
        UPDATE Catalogo.TipoAntecedente SET
            Nombre = CASE WHEN :c_nombre=1 THEN :nombre ELSE Nombre END,
            GrupoCOIP = CASE WHEN :c_grupoCoip=1 THEN :grupoCoip ELSE GrupoCOIP END,
            Estado = CASE WHEN :c_estado=1
                         THEN CASE :estado WHEN 'A' THEN 'Activo' ELSE 'Inactivo' END
                         ELSE Estado END,
            VigenciaDesde = CASE WHEN :c_vigenciaDesde=1 THEN :vigenciaDesde ELSE VigenciaDesde END,
            VigenciaHasta = CASE WHEN :c_vigenciaHasta=1 THEN :vigenciaHasta ELSE VigenciaHasta END
        WHERE IdTipoAntecedente=TRY_CAST(:id AS int)
    """,
    bloquear_vigencia="""
        SELECT CAST(IdTipoAntecedente AS varchar(10)) AS id,
               CASE Estado WHEN 'Activo' THEN 'A' ELSE 'I' END AS estado,
               GrupoCOIP AS grupoCoip, Nombre AS nombre, Categoria AS categoria,
               PuedeImpedirVinculacion AS puedeImpedirVinculacion,
               VigenciaDesde AS vigenciaDesde, VigenciaHasta AS vigenciaHasta
        FROM Catalogo.TipoAntecedente WITH (UPDLOCK,HOLDLOCK)
        WHERE IdTipoAntecedente=TRY_CAST(:id AS int)
    """,
)


def _campo_json(f: Campo, *, editable: bool | None = None) -> dict[str, Any]:
    return {
        "nombre": f.nombre,
        "etiqueta": f.etiqueta,
        "tipo": f.tipo,
        "editable": f.editable if editable is None else editable,
        "nulo": f.nulo,
        "maximo": f.maximo,
        "minimo": f.minimo,
        "opciones": list(f.opciones),
    }


# Literales completos por origen (Bandit B608): códigos activos para las listas del alta
_OPCIONES_DINAMICAS = {
    "canales": "SELECT CodigoCanal FROM Canal.Canal WHERE Estado = 'A' ORDER BY CodigoCanal",
    "grupos": (
        "SELECT Codigo FROM ProductosFinancieros.GrupoProducto WHERE Estado = 'A'"
        " ORDER BY Orden, Codigo"
    ),
    "redes": "SELECT CodigoRed FROM ProductosFinancieros.Red WHERE Estado = 'A' ORDER BY CodigoRed",
    # Fuente única de la categoría (FK de Comisiones.Categoria). BASICO se ofrece: un
    # servicio básico se registra con valor 0 y los disparadores 57283 lo exigen.
    "categorias-servicio": (
        "SELECT Codigo FROM Transacciones.CategoriaServicio ORDER BY PermiteCobro, Codigo"
    ),
    "secciones-ciiu": (
        "SELECT CodigoCIIU FROM Catalogo.ActividadEconomica"
        " WHERE Nivel = 1 AND Estado = 'A' AND VersionCIIU = '4.0'"
        " AND VigenciaDesde <= :fecha AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)"
        " ORDER BY CodigoCIIU"
    ),
}


def _opciones_dinamicas(conn: Connection | None, origen: str) -> list[str]:
    if conn is None:
        return []
    if origen == "paises":
        return sorted(pais["codigo_pais"] for pais in repository.listar_paises(conn))
    sql = _OPCIONES_DINAMICAS.get(origen)
    if sql is None:
        return []
    parametros = {"fecha": hoy()} if origen == "secciones-ciiu" else {}
    return [str(c) for c in conn.execute(text(sql), parametros).scalars()]


def descriptores(conn: Connection | None = None) -> list[dict[str, Any]]:
    """Catálogos y sus campos: el frontend dibuja la tabla, la edición y el alta con esto."""
    salida = []
    for clave in CATALOGOS:
        c = _catalogo(clave, conn)
        alta_baja = _configuracion_alta(c)
        campos_alta = []
        for f in alta_baja.campos:
            campo = _campo_json(f, editable=True)
            if f.opciones_de:
                campo["opciones"] = _opciones_dinamicas(conn, f.opciones_de)
            campos_alta.append(campo)
        salida.append(
            {
                "clave": c.clave,
                "nombre": c.nombre,
                "descripcion": c.descripcion,
                "permiteCrear": c.permite_crear,
                "campos": [_campo_json(f) for f in c.campos],
                # Alta genérica (vacío = sin alta desde esta pantalla)
                "camposAlta": campos_alta,
                "permiteEliminar": bool(alta_baja.eliminar),
                # Crear o eliminar pide el código de confirmación (confirmacion.py)
                "requiereConfirmacion": c.clave in CATALOGOS_CON_CONFIRMACION,
                # Alta, edición y baja quedan pendientes de otra persona (aprobacion.py)
                "requiereAprobacion": c.clave in CATALOGOS_CON_APROBACION,
                "ambito": c.ambito,
                # Alta, edición y baja solo para el administrador de plataforma
                "soloPlataforma": c.comun,
                **({"estadoEditable": False} if not c.estado_editable else {}),
            }
        )
    return salida


def _catalogo(clave: str, conn: Connection | None = None) -> Catalogo:
    catalogo = CATALOGOS.get(clave)
    if catalogo is None:
        raise problema(404, "CATALOGO_NO_EXISTE", "Ese catálogo no existe.")
    if (
        clave == "tipos-direccion"
        and conn is not None
        and tipos_direccion.tiene_vigencia(conn)
    ):
        return _TIPOS_DIRECCION_VIGENCIA
    if conn is not None:
        motivos_estado = _MOTIVOS_ESTADO_VIGENCIA.get(clave)
        if motivos_estado is not None and vigencias.instalada(conn, catalogo.tabla):
            return motivos_estado
        if clave == "tipos-relacion-cliente" and vigencias.instalada(
            conn, catalogo.tabla
        ):
            return _TIPOS_RELACION_VIGENCIA
        if clave == "denominaciones" and vigencias.instalada(conn, catalogo.tabla):
            return _DENOMINACIONES_VIGENCIA
        if clave == "tipos-retencion" and vigencias.instalada(conn, catalogo.tabla):
            return _TIPOS_RETENCION_VIGENCIA
        if clave == "sistemas-amortizacion" and vigencias.instalada(
            conn, catalogo.tabla
        ):
            return _AMORTIZACION_VIGENCIA
        if clave == "clases-documento-cliente" and vigencias.instalada(
            conn, catalogo.tabla
        ):
            return _CLASE_DOCUMENTO_VIGENCIA
        if clave == "motivos-bloqueo-cuenta" and vigencias.instalada(
            conn, catalogo.tabla
        ):
            return _BLOQUEO_CUENTA_VIGENCIA
        if clave == "motivos-rechazo-interbancario" and vigencias.instalada(
            conn, catalogo.tabla
        ):
            return _RECHAZO_INTERBANCARIO_VIGENCIA
        if clave == "instituciones-financieras" and vigencias.instalada(
            conn, "Catalogo.InstitucionFinanciera"
        ):
            return _INSTITUCIONES_VIGENCIA
        if clave == "paises" and vigencias.instalada(conn, "Catalogo.Paises"):
            return _PAISES_VIGENCIA
        if clave == "ciudades" and vigencias.instalada(conn, "Catalogo.Ciudad"):
            return _CIUDADES_VIGENCIA
        if clave == "tipos-antecedente" and vigencias.instalada(
            conn, "Catalogo.TipoAntecedente"
        ):
            return _ANTECEDENTES_VIGENCIA
    return catalogo


def _invalido(etiqueta: str, motivo: str) -> Exception:
    return problema(422, "DATOS_INVALIDOS", f"{etiqueta}: {motivo}")


def _valor(campo: Campo, valor: Any) -> Any:
    """Valida un valor recibido según el tipo del campo y lo deja listo para la BD."""
    if valor is None or (
        campo.tipo == "texto" and isinstance(valor, str) and not valor.strip()
    ):
        if campo.nulo:
            return None
        raise _invalido(campo.etiqueta, "es obligatorio.")
    if campo.tipo == "texto":
        if not isinstance(valor, str):
            raise _invalido(campo.etiqueta, "debe ser texto.")
        valor = valor.strip()
        if not _SIN_CONTROL.match(valor):
            raise _invalido(campo.etiqueta, "escríbelo en una sola línea.")
        if campo.patron and not re.match(campo.patron, valor):
            raise _invalido(campo.etiqueta, "tiene un formato no válido.")
        if campo.maximo and len(valor) > campo.maximo:
            raise _invalido(
                campo.etiqueta, f"usa {campo.maximo} caracteres como máximo."
            )
        return valor
    if campo.tipo == "opcion" and campo.opciones_de:
        if not isinstance(valor, str) or not valor.strip():
            raise _invalido(campo.etiqueta, "es obligatorio.")
        return valor.strip().upper()
    if campo.tipo == "opcion":
        if valor not in campo.opciones:
            raise _invalido(campo.etiqueta, f"elige {' o '.join(campo.opciones)}.")
        return valor
    if campo.tipo == "booleano":
        if not isinstance(valor, bool):
            raise _invalido(campo.etiqueta, "debe ser sí o no.")
        return valor
    if campo.tipo == "fecha":
        if not isinstance(valor, str):
            raise _invalido(campo.etiqueta, "usa una fecha AAAA-MM-DD.")
        try:
            return date.fromisoformat(valor)
        except ValueError:
            raise _invalido(campo.etiqueta, "usa una fecha AAAA-MM-DD.") from None
    if campo.tipo == "entero":
        if isinstance(valor, bool) or not isinstance(valor, int):
            raise _invalido(campo.etiqueta, "debe ser un número entero.")
        if (campo.minimo is not None and valor < campo.minimo) or (
            campo.maximo is not None and valor > campo.maximo
        ):
            raise _invalido(
                campo.etiqueta, f"debe estar entre {campo.minimo} y {campo.maximo}."
            )
        return valor
    # dinero y porcentaje: números con 2 y 4 decimales
    if isinstance(valor, bool) or not isinstance(valor, (int, float, str)):
        raise _invalido(campo.etiqueta, "debe ser un número.")
    try:
        numero = Decimal(str(valor))
    except InvalidOperation:
        raise _invalido(campo.etiqueta, "debe ser un número.") from None
    if not numero.is_finite():
        raise _invalido(campo.etiqueta, "debe ser un número.")
    decimales = {"dinero": 2, "porcentaje": 4}.get(campo.tipo, 6)
    if numero != numero.quantize(Decimal(1).scaleb(-decimales)):
        raise _invalido(campo.etiqueta, f"usa {decimales} decimales como máximo.")
    if campo.tipo == "porcentaje":
        # Fracción anual: 0.16 = 16 %. La tasa nominal no puede ser 0 (CK de la tabla)
        minimo_ok = numero > 0 if campo.nombre == "tasaNominalAnual" else numero >= 0
        if not minimo_ok or numero > 1:
            raise _invalido(campo.etiqueta, "debe estar entre 0 y 100 %.")
        return numero
    if campo.tipo == "numero":
        if numero < 0 or numero > Decimal("99999999.999999"):
            raise _invalido(campo.etiqueta, "está fuera de rango.")
        return numero
    minimo = Decimal(campo.minimo) if campo.minimo is not None else Decimal("0.01")
    if numero < minimo or numero > _MAX_DINERO:
        raise _invalido(campo.etiqueta, "está fuera de rango.")
    return numero


def _cambios(catalogo: Catalogo, cuerpo: dict[str, Any]) -> dict[str, Any]:
    if not cuerpo:
        raise problema(
            400, "DATOS_INVALIDOS", "Envíe al menos un campo para actualizar."
        )
    admitidos = catalogo.editables | ({"estado"} if catalogo.estado_editable else set())
    if catalogo.clave == "comisiones":
        # Conserva la respuesta del contrato legado para solicitudes directas.
        admitidos |= {"valor", "vigenciaHasta"}
    desconocidos = set(cuerpo) - admitidos
    if desconocidos:
        raise problema(
            400,
            "DATOS_INVALIDOS",
            f"Campos que no se editan en este catálogo: {', '.join(sorted(desconocidos))}.",
        )
    cambios: dict[str, Any] = {}
    for campo in catalogo.campos:
        if campo.nombre in cuerpo:
            cambios[campo.nombre] = _valor(campo, cuerpo[campo.nombre])
    if "estado" in cuerpo:
        if cuerpo["estado"] not in ("A", "I"):
            raise _invalido("Estado", "debe ser A (activo) o I (inactivo).")
        cambios["estado"] = cuerpo["estado"]
    return cambios


def _rows(conn: Connection, sql: str) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(text(sql)).mappings()]


def _normalizar(fila: dict[str, Any]) -> dict[str, Any]:
    # char(1) puede traer espacios; los bit llegan como bool
    if "obligatorioNatural" in fila:
        fila["vigenciaProtegida"] = bool(
            fila["obligatorioNatural"]
            or fila["obligatorioJuridico"]
            or fila["codigo"] in clases_documento_cliente.EVIDENCIAS_CONDICIONALES
        )
    return {**fila, "estado": str(fila["estado"]).strip()}


def _salida(fila: dict[str, Any]) -> dict[str, Any]:
    """Montos y tasas como número en el JSON (como Money), no como texto."""
    return {k: float(v) if isinstance(v, Decimal) else v for k, v in fila.items()}


def listar(conn: Connection, clave: str) -> list[dict[str, Any]]:
    return [_salida(_normalizar(f)) for f in _rows(conn, _catalogo(clave, conn).listar)]


def _fila(conn: Connection, catalogo: Catalogo, id_: str) -> dict[str, Any] | None:
    return next(
        (_normalizar(f) for f in _rows(conn, catalogo.listar) if f["id"] == id_), None
    )


def _validar_fila(final: dict[str, Any]) -> None:
    """Reglas que cruzan campos, antes de que la BD las rechace con un 500 (CK)."""
    hasta = final.get("vigenciaHasta")
    if hasta is not None and hasta <= final["vigenciaDesde"]:
        raise _invalido("Vigente hasta", "debe ser posterior a la fecha de inicio.")
    if final.get("tipoCalculo") == "Porcentaje" and final["valor"] > 100:
        raise _invalido("Valor", "en porcentaje no puede pasar de 100.")


def _validar_vigencia(datos: dict[str, Any]) -> None:
    desde, hasta = datos.get("vigenciaDesde"), datos.get("vigenciaHasta")
    if desde is not None and hasta is not None and hasta < desde:
        raise _invalido(
            "Vigente hasta", "debe ser igual o posterior a la fecha de inicio."
        )


def _validar_tasa(
    _conn: Connection, actual: dict[str, Any], cambios: dict[str, Any]
) -> None:
    """Una tasa de crédito necesita plazo. Pueden coexistir varias tasas del mismo tipo:
    el solapamiento se valida al vincularlas a un producto o subproducto."""
    final = {**actual, **cambios}
    minimo, maximo = final["montoMinimo"], final["montoMaximo"]
    if minimo is not None and maximo is not None and maximo < minimo:
        raise _invalido("Monto máximo", "debe ser mayor o igual que el mínimo.")
    if final["tipoTasa"] != "CREDITO":
        return
    if final["plazoMaximoMeses"] is None:
        raise _invalido("Plazo máximo (meses)", "es obligatorio en tasas de crédito.")


def aplicar_cambios(
    conn: Connection, catalogo: Catalogo, id_: str, cambios: dict[str, Any]
) -> None:
    parametros: dict[str, Any] = {"id": id_}
    for nombre in (*catalogo.editables, "estado"):
        parametros[f"c_{nombre}"] = nombre in cambios
        parametros[nombre] = cambios.get(nombre)
    conn.execute(text(catalogo.actualizar), parametros)


def actualizar(
    conn: Connection,
    clave: str,
    id_: str,
    cuerpo: dict[str, Any],
    usuario: Usuario,
    ip: str,
) -> dict[str, Any]:
    catalogo = _catalogo(clave, conn)
    cambios = _cambios(catalogo, cuerpo)
    if catalogo.bloquear_vigencia is not None:
        fila = (
            conn.execute(text(catalogo.bloquear_vigencia), {"id": id_})
            .mappings()
            .one_or_none()
        )
        actual = _normalizar(dict(fila)) if fila is not None else None
    else:
        actual = _fila(conn, catalogo, id_)
    if actual is None:
        raise problema(404, "REGISTRO_NO_ENCONTRADO", "El registro no existe.")
    # E1-09 AC 5: antes y después de cada campo que cambia (lo demás no cambia)
    antes = {k: actual.get(k) for k in sorted(cambios)}
    despues = {k: cambios[k] for k in sorted(cambios)}
    with (
        funcion_pendiente("FUNCION_PARAMETRO_APROBACION", conn, usuario),
        auditar(
            "ACTUALIZAR",
            catalogo.tabla,
            usuario,
            ip,
            f"CAT-EDITAR {clave} antes={_json(antes)} despues={_json(despues)}",
            id_,
            cambios={
                "antes": _salida(actual),
                "despues": _salida({**actual, **cambios}),
            },
        ) as registro,
    ):
        try:
            if clave == "comisiones" and any(
                k in cambios and cambios[k] != actual.get(k)
                for k in ("valor", "vigenciaHasta")
            ):
                raise problema(
                    501,
                    "APROBACION_PARAMETRO_NO_DISPONIBLE",
                    "Use el flujo de aprobación de tarifas de comisiones.",
                )
            final = {**actual, **cambios}
            if catalogo.bloquear_vigencia is not None:
                if final.get("vigenciaProtegida") and (
                    final["vigenciaDesde"] is not None
                    or final["vigenciaHasta"] is not None
                ):
                    raise problema(
                        422,
                        "VIGENCIA_DOCUMENTAL_PROTEGIDA",
                        "Los respaldos exigidos no admiten fechas de vigencia.",
                    )
                _validar_vigencia(final)
            else:
                _validar_fila(final)
            if clave == "tasas-interes":
                _validar_tasa(conn, actual, cambios)
            aplicar_cambios(conn, catalogo, id_, cambios)
            if catalogo.bloquear_vigencia is not None and (
                "vigenciaDesde" in cambios or "vigenciaHasta" in cambios
            ):
                registro.confirmar(
                    conn,
                    cambios={
                        "antes": json.loads(_json(antes)),
                        "despues": json.loads(_json(despues)),
                    },
                )
            conn.commit()
        except DBAPIError as exc:
            conn.rollback()
            raise _error_bd(exc) from None
        except Exception:
            conn.rollback()
            raise
    fila = _fila(conn, catalogo, id_)
    if fila is None:
        raise problema(500, "ERROR_INTERNO", "Error interno del servidor.")
    return _salida(fila)


# ---------- Alta y baja (E1-09 #109) ----------
# Sin alta ni baja: sistemas de amortización y canales (su comportamiento es código),
# comisiones (el tipo de cálculo cambia qué datos exige; alta con pantalla propia) y
# tasas (alta en POST /catalogos/tasas-interes). Una baja solo procede sin uso: lo que
# se usa se desactiva (409 ITEM_EN_USO). El SQL de cada catálogo es fijo.

_CODIGO = r"^[A-Za-z0-9_-]{2,15}$"


@dataclass(frozen=True)
class AltaBaja:
    campos: tuple[Campo, ...] = ()  # vacío = sin alta
    insertar: str | None = None
    en_uso: str = ""
    eliminar: str = ""


_ALTA_BAJA: dict[str, AltaBaja] = {
    "tasas-interes": AltaBaja(
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM ProductosFinancieros.ProductoTasaInteres
                WHERE IdTasaInteres = TRY_CAST(:id AS int)) THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Credito.TasaInteres WHERE IdTasaInteres = TRY_CAST(:id AS int)",
    ),
    "comisiones": AltaBaja(
        campos=(
            Campo("codigo", "Código", maximo=10, patron=_CODIGO),
            Campo("grupo", "Producto", "opcion", opciones_de="grupos"),
            Campo(
                "naturaleza", "Naturaleza", "opcion", opciones=("COMISION", "RECARGO")
            ),
            Campo(
                "tipoComision",
                "Tipo",
                "opcion",
                opciones=(
                    "Retiro",
                    "Transferencia",
                    "Consulta",
                    "Mantenimiento",
                    "Emision Tarjeta",
                    "Reposicion Tarjeta",
                    "Chequera",
                    "Certificado",
                    "Cheque Protestado",
                    "Gastos Cobranza",
                    "Precancelacion",
                    "Otro",
                ),
            ),
            Campo("tipoCalculo", "Cálculo", "opcion", opciones=("Fijo", "Porcentaje")),
            Campo("valor", "Valor (USD o %)", "numero", minimo=0),
            Campo(
                "categoria",
                "Categoría del servicio",
                "opcion",
                opciones_de="categorias-servicio",
            ),
            Campo(
                "valorMaximo", "Cargo máximo autorizado", "numero", nulo=True, minimo=0
            ),
            Campo(
                "montoMinimo", "Cobro mínimo (solo %)", "dinero", nulo=True, minimo=0
            ),
            Campo(
                "montoMaximo", "Cobro máximo (solo %)", "dinero", nulo=True, minimo=0
            ),
            Campo("codigoCanal", "Canal", "opcion", opciones_de="canales"),
            Campo("descripcion", "Descripción", maximo=250),
            Campo("vigenciaDesde", "Vigente desde", "fecha"),
        ),
        # El canal se busca por su código: si no existe o está inactivo, no inserta
        insertar="""
            SET NOCOUNT ON;
            DECLARE @Ids TABLE (IdComision varchar(10));
            INSERT INTO Transacciones.Comisiones (CodigoComision, TipoComision, TipoCalculo,
                Valor, MontoMinimo, MontoMaximo, IdCanal, Descripcion, VigenciaDesde,
                Categoria, ValorMaximo, Naturaleza, IdGrupoProducto)
            OUTPUT CAST(inserted.IdComision AS varchar(10)) INTO @Ids
            SELECT :codigo, :tipoComision, :tipoCalculo, :valor, :montoMinimo, :montoMaximo,
                   c.IdCanal, :descripcion, :vigenciaDesde, :categoria, :valorMaximo,
                   :naturaleza, g.IdGrupoProducto
            FROM Canal.Canal AS c
            JOIN ProductosFinancieros.GrupoProducto AS g ON g.Codigo = :grupo AND g.Estado = 'A'
            WHERE c.CodigoCanal = :codigoCanal AND c.Estado = 'A';
            -- La presentación y el cálculo leen ComisionValor, que llena el disparador
            -- trg_Comisiones_ValorInicial (E1-12). Sin él, el alta quedaría invisible:
            -- se revierte en vez de confirmar y responder 500.
            IF EXISTS (SELECT 1 FROM @Ids AS i WHERE NOT EXISTS (
                SELECT 1 FROM Transacciones.ComisionValor AS v
                WHERE v.IdComision = TRY_CAST(i.IdComision AS int)))
                THROW 57291, N'Falta la versión inicial de la tarifa (E1-12).', 1;
            SELECT IdComision FROM @Ids;
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM ProductosFinancieros.ProductoComision
                    WHERE IdComision = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Transacciones.TransaccionComision
                    WHERE IdComision = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Transacciones.ComisionTipoTransaccion
                    WHERE IdComision = TRY_CAST(:id AS int))
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Transacciones.Comisiones WHERE IdComision = TRY_CAST(:id AS int)",
    ),
    "sistemas-amortizacion": AltaBaja(
        campos=(
            Campo("codigo", "Código", maximo=10, patron=r"^[A-Za-z]{3,10}$"),
            Campo("nombre", "Nombre", maximo=60),
            Campo("descripcion", "Descripción", maximo=250),
        ),
        insertar="""
            INSERT INTO Catalogo.SistemaAmortizacion (Codigo, Nombre, Descripcion)
            OUTPUT inserted.Codigo
            VALUES (:codigo, :nombre, :descripcion)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM ProductosFinancieros.ProductoSistemaAmortizacion
                    WHERE CodigoSistema = :id)
                OR EXISTS (SELECT 1 FROM Credito.CreditoSolicitud WHERE SistemaAmortizacion = :id)
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Catalogo.SistemaAmortizacion WHERE Codigo = :id",
    ),
    "canales": AltaBaja(
        campos=(
            Campo("codigo", "Código", maximo=10, patron=_CODIGO),
            Campo("nombre", "Nombre", maximo=50),
            Campo("descripcion", "Descripción", maximo=200),
            Campo(
                "modo", "Modo", "opcion", opciones=("Digital", "Presencial", "Ambos")
            ),
            Campo("requiereTarjeta", "Requiere tarjeta", "booleano"),
            Campo("requierePin", "Requiere PIN", "booleano"),
            Campo("requiereTerminal", "Requiere terminal", "booleano"),
            Campo("requiereJornadaCaja", "Requiere jornada de caja", "booleano"),
        ),
        insertar="""
            INSERT INTO Canal.Canal (CodigoCanal, NombreCanal, Descripcion, ModoDigitalPresencial,
                RequiereTarjeta, RequierePin, RequiereTerminal, RequiereJornadaCaja)
            OUTPUT CAST(inserted.IdCanal AS varchar(10))
            VALUES (:codigo, :nombre, :descripcion, :modo, :requiereTarjeta, :requierePin,
                    :requiereTerminal, :requiereJornadaCaja)
        """,
    ),
    "seguros": AltaBaja(
        campos=(
            Campo("codigo", "Código", maximo=15, patron=_CODIGO),
            Campo("grupo", "Producto", "opcion", opciones_de="grupos"),
            Campo("nombre", "Nombre", maximo=60),
            Campo("aseguradora", "Aseguradora", nulo=True, maximo=100),
            Campo("tipoCalculo", "Cálculo", "opcion", opciones=("Fijo", "Porcentaje")),
            Campo("valor", "Valor", "numero", minimo=0),
            Campo("vigenciaDesde", "Vigente desde", "fecha"),
        ),
        insertar="""
            INSERT INTO Credito.Seguro (CodigoSeguro, Nombre, Aseguradora, TipoCalculo, Valor,
                VigenciaDesde, IdGrupoProducto)
            OUTPUT CAST(inserted.IdSeguro AS varchar(10))
            SELECT :codigo, :nombre, :aseguradora, :tipoCalculo, :valor, :vigenciaDesde,
                   g.IdGrupoProducto
            FROM ProductosFinancieros.GrupoProducto AS g
            WHERE g.Codigo = :grupo AND g.Estado = 'A'
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM ProductosFinancieros.ProductoSeguro
                    WHERE IdSeguro = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Credito.CreditoPlanDetalleRubro
                    WHERE IdSeguro = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Credito.TipoCreditoSeguro
                    WHERE IdSeguro = TRY_CAST(:id AS int))
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Credito.Seguro WHERE IdSeguro = TRY_CAST(:id AS int)",
    ),
    "grupos-producto": AltaBaja(
        campos=(
            Campo("codigo", "Código", maximo=10, patron=r"^[A-Za-z0-9]{2,10}$"),
            Campo("nombre", "Nombre", maximo=60),
            Campo(
                "naturaleza",
                "Naturaleza",
                "opcion",
                opciones=("Cuenta", "Tarjeta", "Credito", "Inversion"),
            ),
            Campo("descripcion", "Descripción", nulo=True, maximo=250),
            Campo("orden", "Orden", "entero", minimo=1, maximo=999),
        ),
        insertar="""
            INSERT INTO ProductosFinancieros.GrupoProducto (Codigo, Nombre, Naturaleza,
                Descripcion, Orden)
            OUTPUT CAST(inserted.IdGrupoProducto AS varchar(10))
            VALUES (:codigo, :nombre, :naturaleza, :descripcion, :orden)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM ProductosFinancieros.Producto
                    WHERE IdGrupoProducto = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Transacciones.Comisiones
                    WHERE IdGrupoProducto = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Credito.Seguro WHERE IdGrupoProducto = TRY_CAST(:id AS int))
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM ProductosFinancieros.GrupoProducto WHERE IdGrupoProducto = TRY_CAST(:id AS int)",
    ),
    "segmentos-credito": AltaBaja(
        campos=(
            Campo("codigo", "Código (2 letras)", maximo=2, patron=r"^[A-Za-z]{2}$"),
            Campo("nombre", "Nombre", maximo=60),
            Campo(
                "grupo",
                "Grupo",
                "opcion",
                opciones=(
                    "PRODUCTIVO",
                    "CONSUMO",
                    "EDUCATIVO",
                    "VIVIENDA",
                    "MICROCREDITO",
                ),
            ),
            Campo(
                "segmentoContable",
                "Cartera contable",
                "opcion",
                opciones=(
                    "PRODUCTIVO",
                    "CONSUMO",
                    "EDUCATIVO",
                    "INMOBILIARIO",
                    "VIVIENDA_IP",
                    "MICROCREDITO",
                ),
            ),
            Campo("orden", "Orden", "entero", minimo=1, maximo=999),
        ),
        insertar="""
            INSERT INTO Credito.SegmentoCredito (Codigo, Nombre, Grupo, SegmentoContable, Orden)
            OUTPUT inserted.Codigo
            VALUES (:codigo, :nombre, :grupo, :segmentoContable, :orden)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM Credito.TipoCredito WHERE Subsegmento = :id)
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Credito.SegmentoCredito WHERE Codigo = :id",
    ),
    "bines": AltaBaja(
        campos=(
            Campo("codigo", "BIN (6 a 8 dígitos)", maximo=8, patron=r"^[0-9]{6,8}$"),
            Campo("red", "Red", "opcion", opciones_de="redes"),
        ),
        insertar="""
            INSERT INTO Tarjeta.BIN (CodigoBIN, IdRed)
            OUTPUT CAST(inserted.IdBIN AS varchar(10))
            SELECT :codigo, r.IdRed FROM ProductosFinancieros.Red AS r
            WHERE r.CodigoRed = :red AND r.Estado = 'A'
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM ProductosFinancieros.SubProducto
                    WHERE IdBIN = TRY_CAST(:id AS int))
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Tarjeta.BIN WHERE IdBIN = TRY_CAST(:id AS int)",
    ),
    "redes": AltaBaja(
        campos=(
            Campo("codigo", "Código", maximo=20, patron=_CODIGO),
            Campo("nombre", "Nombre", maximo=60),
            Campo("descripcion", "Descripción", nulo=True, maximo=250),
            Campo("ingresoMinimo", "Ingreso mínimo", "dinero", nulo=True, minimo=0),
            Campo(
                "edadMinima", "Edad mínima", "entero", nulo=True, minimo=16, maximo=99
            ),
            Campo("requiereCuentaActiva", "Requiere cuenta activa", "booleano"),
        ),
        insertar="""
            INSERT INTO ProductosFinancieros.Red (CodigoRed, Nombre, Descripcion, IngresoMinimo,
                EdadMinima, RequiereCuentaActiva)
            OUTPUT CAST(inserted.IdRed AS varchar(10))
            VALUES (:codigo, :nombre, :descripcion, :ingresoMinimo, :edadMinima,
                    :requiereCuentaActiva)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM ProductosFinancieros.Producto
                    WHERE IdRed = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Tarjeta.BIN WHERE IdRed = TRY_CAST(:id AS int))
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM ProductosFinancieros.Red WHERE IdRed = TRY_CAST(:id AS int)",
    ),
    "denominaciones": AltaBaja(
        campos=(
            Campo("tipoPieza", "Tipo", "opcion", opciones=("Billete", "Moneda")),
            Campo("valor", "Valor", "dinero"),
            Campo("descripcion", "Descripción", maximo=50),
        ),
        insertar="""
            INSERT INTO Catalogo.Denominacion (TipoPieza, Valor, Descripcion)
            OUTPUT CAST(inserted.IdDenominacion AS varchar(10))
            VALUES (:tipoPieza, :valor, :descripcion)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM Boveda.BilleteSerie WHERE IdDenominacion = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Boveda.ArqueoBovedaDenominacion WHERE IdDenominacion = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM ATM.Gaveta WHERE IdDenominacion = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Boveda.BovedaDenominacion WHERE IdDenominacion = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Boveda.MovimientoBovedaDenominacion WHERE IdDenominacion = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Caja.DevolucionCajaDenominacion WHERE IdDenominacion = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Caja.DotacionCajaDenominacion WHERE IdDenominacion = TRY_CAST(:id AS int))
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Catalogo.Denominacion WHERE IdDenominacion = TRY_CAST(:id AS int)",
    ),
    "tipos-movimiento-caja": AltaBaja(
        campos=(
            Campo("codigo", "Código", maximo=20, patron=_CODIGO),
            Campo("descripcion", "Descripción", maximo=150),
            Campo("naturaleza", "Naturaleza", "opcion", opciones=("Ingreso", "Egreso")),
        ),
        insertar="""
            INSERT INTO Caja.TipoMovimientoCaja (Codigo, Descripcion, Naturaleza)
            OUTPUT CAST(inserted.IdTipoMovimientoCaja AS varchar(10))
            VALUES (:codigo, :descripcion, CASE :naturaleza WHEN 'Ingreso' THEN 'I' ELSE 'E' END)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM Caja.MovimientosCaja
                WHERE IdTipoMovimiento = TRY_CAST(:id AS int)) THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Caja.TipoMovimientoCaja WHERE IdTipoMovimientoCaja = TRY_CAST(:id AS int)",
    ),
    # Alta de una división CIIU dentro de una sección existente (las 21 secciones vienen
    # de la migración): el área es el nombre de la sección
    "actividades-economicas": AltaBaja(
        campos=(
            Campo("seccion", "Sección CIIU", "opcion", opciones_de="secciones-ciiu"),
            Campo("codigoCiiu", "Código de división", maximo=2, patron=r"^[0-9]{2}$"),
            Campo("descripcion", "Descripción", maximo=200),
        ),
        insertar="""
            INSERT INTO Catalogo.ActividadEconomica
                (Descripcion, AreaActividad, Estado, FechaRegistro, CodigoCIIU, Nivel,
                 IdActividadPadre, VersionCIIU)
            OUTPUT CAST(inserted.IdActividadEconomica AS varchar(10))
            SELECT :descripcion, LEFT(s.Descripcion, 100), 'A', SYSDATETIME(), :codigoCiiu, 2,
                   s.IdActividadEconomica, s.VersionCIIU
            FROM Catalogo.ActividadEconomica AS s WITH (HOLDLOCK)
            WHERE s.CodigoCIIU = :seccion AND s.Nivel = 1 AND s.VersionCIIU = '4.0'
              AND s.Estado = 'A' AND s.VigenciaDesde <= :fecha
              AND (s.VigenciaHasta IS NULL OR s.VigenciaHasta >= :fecha)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM Clientes.Cliente
                WHERE IdActividadEconomica = TRY_CAST(:id AS int)) THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Catalogo.ActividadEconomica WHERE IdActividadEconomica = TRY_CAST(:id AS int)",
    ),
    "tipos-antecedente": AltaBaja(
        campos=(
            Campo("nombre", "Nombre", maximo=150),
            Campo("grupoCoip", "Grupo del COIP", nulo=True, maximo=200),
            # Crítico: no se vincula; Alto: lo revisa el supervisor
            Campo("categoria", "Categoría", "opcion", opciones=("Critico", "Alto")),
        ),
        insertar="""
            INSERT INTO Catalogo.TipoAntecedente
                (Nombre, GrupoCOIP, Categoria, PuedeImpedirVinculacion)
            OUTPUT CAST(inserted.IdTipoAntecedente AS varchar(10))
            VALUES (:nombre, :grupoCoip, :categoria,
                    CASE :categoria WHEN 'Critico' THEN 1 ELSE 0 END)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM Clientes.RiesgoCliente
                WHERE IdTipoAntecedente = TRY_CAST(:id AS int)) THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Catalogo.TipoAntecedente WHERE IdTipoAntecedente = TRY_CAST(:id AS int)",
    ),
    "paises": AltaBaja(
        campos=(
            Campo(
                "codigoPais", "Código (ISO alfa-3)", maximo=3, patron=r"^[A-Za-z]{3}$"
            ),
            Campo("codigoNumerico", "Código numérico", maximo=3, patron=r"^[0-9]{3}$"),
            Campo("nombrePais", "Nombre", maximo=100),
        ),
        insertar="""
            INSERT INTO Catalogo.Paises (CodigoPais, CodigoNumerico, NombrePais)
            OUTPUT inserted.CodigoPais
            VALUES (:codigoPais, :codigoNumerico, :nombrePais)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM Catalogo.Ciudad WHERE CodigoPais = :id)
                OR EXISTS (SELECT 1 FROM Clientes.Cliente WHERE CodigoPaisNacionalidad = :id)
                OR EXISTS (SELECT 1 FROM Transacciones.Transaccion WHERE CodigoPaisOrigen = :id)
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Catalogo.Paises WHERE CodigoPais = :id",
    ),
    "ciudades": AltaBaja(
        campos=(
            # El país se elige de Catalogo.Paises (la FK valida que exista)
            Campo("codigoPais", "País", "opcion", opciones_de="paises"),
            Campo("provincia", "Provincia", maximo=80),
            Campo("nombre", "Nombre", maximo=80),
        ),
        insertar="""
            INSERT INTO Catalogo.Ciudad (CodigoPais, Provincia, Nombre)
            OUTPUT CAST(inserted.IdCiudad AS varchar(10))
            VALUES (:codigoPais, :provincia, :nombre)
        """,
        en_uso="""
            SELECT CASE WHEN EXISTS (SELECT 1 FROM Organizacion.Agencia WHERE IdCiudad = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Clientes.Direcciones WHERE IdCiudad = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Tarjeta.EnviosTarjeta WHERE IdCiudad = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Transacciones.Transaccion WHERE IdCiudad = TRY_CAST(:id AS int))
                OR EXISTS (SELECT 1 FROM Contabilidad.Feriado WHERE IdCiudad = TRY_CAST(:id AS int))
            THEN 1 ELSE 0 END
        """,
        eliminar="DELETE FROM Catalogo.Ciudad WHERE IdCiudad = TRY_CAST(:id AS int)",
    ),
}

_DUPLICADO = re.compile(r"\((2627|2601)\)")
_REFERENCIA = re.compile(r"\(547\)")

_ALTA_CON_VIGENCIA = {
    "denominaciones": """
        INSERT INTO Catalogo.Denominacion
          (TipoPieza, Valor, Descripcion, VigenciaDesde, VigenciaHasta)
        OUTPUT CONVERT(varchar(10), inserted.IdDenominacion)
        VALUES (:tipoPieza,:valor,:descripcion,:vigenciaDesde,:vigenciaHasta)
    """,
    "sistemas-amortizacion": """
        INSERT INTO Catalogo.SistemaAmortizacion (Codigo,Nombre,Descripcion,VigenciaDesde,VigenciaHasta)
        OUTPUT inserted.Codigo
        VALUES (:codigo,:nombre,:descripcion,:vigenciaDesde,:vigenciaHasta)
    """,
    "paises": """
        INSERT INTO Catalogo.Paises (CodigoPais,CodigoNumerico,NombrePais,VigenciaDesde,VigenciaHasta)
        OUTPUT inserted.CodigoPais
        VALUES (:codigoPais,:codigoNumerico,:nombrePais,:vigenciaDesde,:vigenciaHasta)
    """,
    "ciudades": """
        INSERT INTO Catalogo.Ciudad (CodigoPais,Provincia,Nombre,VigenciaDesde,VigenciaHasta)
        OUTPUT CAST(inserted.IdCiudad AS varchar(10))
        VALUES (:codigoPais,:provincia,:nombre,:vigenciaDesde,:vigenciaHasta)
    """,
    "tipos-antecedente": """
        INSERT INTO Catalogo.TipoAntecedente
            (Nombre,GrupoCOIP,Categoria,PuedeImpedirVinculacion,VigenciaDesde,VigenciaHasta)
        OUTPUT CAST(inserted.IdTipoAntecedente AS varchar(10))
        VALUES (:nombre,:grupoCoip,:categoria,CASE :categoria WHEN 'Critico' THEN 1 ELSE 0 END,
                :vigenciaDesde,:vigenciaHasta)
    """,
}


def _configuracion_alta(catalogo: Catalogo) -> AltaBaja:
    alta = _ALTA_BAJA.get(catalogo.clave, AltaBaja())
    insertar_con_fechas = _ALTA_CON_VIGENCIA.get(catalogo.clave)
    if insertar_con_fechas and catalogo.bloquear_vigencia is not None:
        return replace(
            alta, campos=(*alta.campos, *_CAMPOS_VIGENCIA), insertar=insertar_con_fechas
        )
    return alta


def _error_bd(exc: DBAPIError, *, borrando: bool = False) -> Exception:
    """Duplicados y referencias con su código del criterio; lo demás, al traductor común."""
    texto = str(exc.orig)
    if _DUPLICADO.search(texto):
        return problema(
            409, "CODIGO_DUPLICADO", "Ya existe un registro con ese código o nombre."
        )
    if _REFERENCIA.search(texto):
        if borrando:
            return problema(
                409, "ITEM_EN_USO", "El registro se usa en otros datos: desactívelo."
            )
        return problema(
            422,
            "REFERENCIA_INVALIDA",
            "Hay un dato que apunta a un registro que no existe.",
        )
    return traducir_error_bd(exc)


def _json(datos: dict[str, Any]) -> str:
    """Valores del catálogo para la auditoría (no hay datos personales en los catálogos)."""
    return json.dumps(
        _salida(datos), ensure_ascii=False, separators=(",", ":"), default=str
    )


def _validar_alta(clave: str, valores: dict[str, Any]) -> None:
    """Reglas que cruzan campos, antes de que la base las rechace con un CK (500)."""
    if valores.get("tipoCalculo") == "Porcentaje":
        if valores["valor"] > 100:
            raise _invalido("Valor", "en porcentaje no puede pasar de 100.")
        if clave == "comisiones":
            minimo, maximo = valores["montoMinimo"], valores["montoMaximo"]
            if minimo is None or maximo is None:
                raise _invalido(
                    "Cobro mínimo y máximo", "son obligatorios en una comisión en %."
                )
            if maximo < minimo:
                raise _invalido("Cobro máximo", "debe ser mayor o igual que el mínimo.")
    if (
        clave == "comisiones"
        and valores.get("tipoCalculo") == "Fijo"
        and (valores["montoMinimo"] is not None or valores["montoMaximo"] is not None)
    ):
        raise _invalido("Cobro mínimo y máximo", "solo aplican a comisiones en %.")
    if clave == "canales" and valores["requierePin"] and not valores["requiereTarjeta"]:
        raise _invalido("Requiere PIN", "un canal que pide PIN también pide tarjeta.")


def validar_alta_completa(
    clave: str, cuerpo: dict[str, Any], *, catalogo: Catalogo | None = None
) -> tuple[AltaBaja, dict[str, Any]]:
    """Campos del alta ya validados y listos para la base."""
    alta = _configuracion_alta(catalogo or _catalogo(clave))
    if not alta.campos or alta.insertar is None:
        raise problema(
            422, "ALTA_NO_PERMITIDA", "Este catálogo no admite altas desde aquí."
        )
    nombres = {c.nombre for c in alta.campos}
    desconocidos = set(cuerpo) - nombres
    if desconocidos:
        raise problema(
            400,
            "DATOS_INVALIDOS",
            f"Campos que no se usan al crear: {', '.join(sorted(desconocidos))}.",
        )
    valores = {c.nombre: _valor(c, cuerpo.get(c.nombre)) for c in alta.campos}
    for c in alta.campos:
        if c.patron and isinstance(valores[c.nombre], str):
            valores[c.nombre] = valores[c.nombre].upper()
    _validar_alta(clave, valores)
    if clave in _ALTA_CON_VIGENCIA:
        _validar_vigencia(valores)
    return alta, valores


def insertar(conn: Connection, alta: AltaBaja, valores: dict[str, Any]) -> str:
    if alta.insertar is None:  # validar_alta_completa ya lo rechaza
        raise problema(
            422, "ALTA_NO_PERMITIDA", "Este catálogo no admite altas desde aquí."
        )
    nuevo = conn.execute(text(alta.insertar), valores).scalar()
    if nuevo is None:  # INSERT ... SELECT sin la fila de referencia (el canal)
        raise problema(
            422,
            "REFERENCIA_INVALIDA",
            "Hay un dato que apunta a un registro que no existe o está inactivo.",
        )
    return str(nuevo)


def crear(
    conn: Connection, clave: str, cuerpo: dict[str, Any], usuario: Usuario, ip: str
) -> dict[str, Any]:
    catalogo = _catalogo(clave, conn)
    alta, valores = validar_alta_completa(clave, cuerpo, catalogo=catalogo)
    with auditar(
        "CREAR",
        catalogo.tabla,
        usuario,
        ip,
        f"CAT-CREAR {clave} despues={_json(valores)}",
        cambios={"despues": _salida(valores)},
    ) as registro:
        try:
            if clave == "ciudades" and not vigencia_ubicaciones.pais_seleccionable(
                conn, valores["codigoPais"], bloquear=True
            ):
                raise problema(422, "REFERENCIA_INVALIDA", "Elija un país vigente.")
            parametros = (
                {**valores, "fecha": hoy()}
                if clave == "actividades-economicas"
                else valores
            )
            id_ = insertar(conn, alta, parametros)
            registro.id_registro = id_
            if (
                any(
                    valores.get(campo) is not None
                    for campo in ("vigenciaDesde", "vigenciaHasta")
                )
                and clave in _ALTA_CON_VIGENCIA
            ):
                registro.confirmar(
                    conn, cambios={"despues": json.loads(_json(valores))}
                )
            conn.commit()
        except DBAPIError as exc:
            conn.rollback()
            raise _error_bd(exc) from None
        except Exception:
            conn.rollback()
            raise
    fila = _fila(conn, catalogo, id_)
    if fila is None:
        raise problema(500, "ERROR_INTERNO", "Error interno del servidor.")
    return _salida(fila)


def _baja(clave: str) -> AltaBaja:
    baja = _ALTA_BAJA.get(clave)
    if baja is None or not baja.eliminar:
        raise problema(
            422,
            "BAJA_NO_PERMITIDA",
            "Este catálogo no admite eliminar: desactive el registro.",
        )
    return baja


def exigir_sin_uso(conn: Connection, clave: str, id_: str) -> None:
    if conn.execute(text(_baja(clave).en_uso), {"id": id_}).scalar_one():
        raise problema(
            409, "ITEM_EN_USO", "El registro se usa en otros datos: desactívelo."
        )


def borrar(conn: Connection, clave: str, id_: str) -> None:
    exigir_sin_uso(conn, clave, id_)
    conn.execute(text(_baja(clave).eliminar), {"id": id_})


def eliminar(conn: Connection, clave: str, id_: str, usuario: Usuario, ip: str) -> None:
    catalogo = _catalogo(clave)
    _baja(clave)
    actual = _fila(conn, catalogo, id_)
    if actual is None:
        raise problema(404, "REGISTRO_NO_ENCONTRADO", "El registro no existe.")
    if clave == "comisiones":
        raise problema(
            409,
            "COMISION_CON_HISTORIAL",
            "La comisión conserva historial de tarifas: desactive el registro.",
        )
    with auditar(
        "ELIMINAR",
        catalogo.tabla,
        usuario,
        ip,
        f"CAT-ELIMINAR {clave} antes={_json(actual)}",
        id_,
        cambios={"antes": _salida(actual)},
    ):
        try:
            borrar(conn, clave, id_)
            conn.commit()
        except DBAPIError as exc:
            conn.rollback()
            raise _error_bd(exc, borrando=True) from None
        except Exception:
            conn.rollback()
            raise
