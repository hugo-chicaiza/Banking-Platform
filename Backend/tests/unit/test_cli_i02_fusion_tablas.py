"""CLI-I02.3 (#933): ninguna tabla ligada a un cliente queda fuera de la unión de fichas sin decidirlo.

Si esta prueba falla por una tabla nueva: o la unión la mueve (`fusion_movimiento`), o se anota aquí
por qué se queda en la ficha cerrada.
"""

import re
from pathlib import Path

from app.modules.clientes import fusion_movimiento

BACKEND = Path(__file__).resolve().parents[2]

SE_QUEDAN = {
    "Clientes.ConsentimientoFinalidad": "evidencia de lo que se aceptó en esa ficha",
    "Clientes.ConsultaExterna": "constancia atada al consentimiento de esa ficha",
    "Clientes.ExcepcionRequisito": "autorización dada para esa ficha y con fecha de fin",
    "Clientes.PersonaFusion": "es el vínculo entre las dos fichas",
    "Clientes.RiesgoEvaluacionIntento": "evaluación hecha con los datos de esa ficha",
    "Clientes.RiesgoReevaluacion": "turno de esa evaluación; la principal abre el suyo",
    "Clientes.TramiteAlta": "constancia de cómo se abrió esa ficha",
    "Credito.ReporteBuro": "inmutable y atado al consentimiento de esa ficha",
    "Cuentas.CertificadoAportacion": "su huella cubre a quien se emitió; se consulta por la cuenta",
    "Notificaciones.Envio": "constancia de lo que ya se envió",
    "Notificaciones.OrdenCanal": "preferencia de aviso; vale la de la principal",
}
_CREA = re.compile(r"CREATE\s+TABLE\s+\[?(\w+)\]?\.\[?(\w+)\]?\s*\(", re.IGNORECASE)
_AGREGA = re.compile(
    r"ALTER\s+TABLE\s+\[?(\w+)\]?\.\[?(\w+)\]?\s+(?:WITH\s+(?:NO)?CHECK\s+)?ADD\b"
    r"[^;]*?(?:\bIdCliente\w*\s+int\b|REFERENCES\s+\[?Clientes\]?\.\[?Cliente\]?\s*\()",
    re.IGNORECASE,
)
_ENLACE = re.compile(
    r"\bIdCliente\w*\b|REFERENCES\s+\[?Clientes\]?\.\[?Cliente\]?\s*\(", re.IGNORECASE
)


def _cuerpo(sql: str, inicio: int) -> str:
    """Lo que va entre los paréntesis del CREATE TABLE."""
    abiertos, fin = 1, inicio
    while abiertos and fin < len(sql):
        abiertos += {"(": 1, ")": -1}.get(sql[fin], 0)
        fin += 1
    return sql[inicio:fin]


def _ligadas(sql: str) -> set[str]:
    creadas = {
        f"{m[1]}.{m[2]}"
        for m in _CREA.finditer(sql)
        if _ENLACE.search(_cuerpo(sql, m.end()))
    }
    return creadas | {f"{m[1]}.{m[2]}" for m in _AGREGA.finditer(sql)}


def test_toda_tabla_ligada_a_un_cliente_se_mueve_o_se_queda_a_proposito():
    ligadas: set[str] = set()
    for archivo in (BACKEND / "migrations/cooperativa").glob("*.up.sql"):
        ligadas |= _ligadas(archivo.read_text(encoding="utf-8-sig"))
    assert len(ligadas) > 20  # la búsqueda encuentra las que ya existen
    movidas = {
        t for t in ligadas if re.search(rf"\b{t}\b", str(fusion_movimiento._MOVER))
    }
    assert not movidas & SE_QUEDAN.keys()
    assert ligadas - movidas - SE_QUEDAN.keys() == set()
    assert SE_QUEDAN.keys() <= ligadas  # sin excepciones de tablas que ya no están


def test_la_busqueda_reconoce_las_formas_de_ligar_una_tabla():
    assert _ligadas("""
        CREATE TABLE A.Una (Id int, IdCliente int NOT NULL);
        CREATE TABLE [A].[Dos] (Id int CHECK (Id > 0), IdDuenio int REFERENCES Clientes.Cliente(IdCliente));
        CREATE TABLE A.Ajena (Id int);
        ALTER TABLE A.Tres ADD IdClienteTitular int NULL;
        ALTER TABLE A.Cuatro WITH CHECK ADD CONSTRAINT FK_X FOREIGN KEY (IdDuenio)
            REFERENCES Clientes.Cliente (IdCliente);
        ALTER TABLE A.Ajena ADD Nota int NULL;
    """) == {"A.Una", "A.Dos", "A.Tres", "A.Cuatro"}
