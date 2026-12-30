from datetime import date

from sqlalchemy import create_engine

from app.modules.catalogos import clases_documento_cliente as clases


def test_picker_y_validacion_excluyen_clases_fuera_de_vigencia(monkeypatch):
    monkeypatch.setattr(clases.vigencias, "instalada", lambda *_: True)
    monkeypatch.setattr(clases, "hoy", lambda: date(2026, 12, 30))
    with create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS Catalogo")
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.ClaseDocumentoCliente (
                Codigo TEXT, Nombre TEXT, Estado TEXT, ObligatorioNatural INTEGER,
                ObligatorioJuridico INTEGER, VigenciaDesde DATE, VigenciaHasta DATE
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO Catalogo.ClaseDocumentoCliente VALUES
                ('ACTUAL','Actual','A',0,0,'2026-12-30','2026-12-30'),
                ('FUTURA','Futura','A',0,0,'2026-12-31',NULL),
                ('VENCIDA','Vencida','A',0,0,NULL,'2026-12-29'),
                ('SIN_FECHAS','Sin fechas','A',1,0,NULL,NULL),
                ('INACTIVA','Inactiva','I',0,0,NULL,NULL)
        """)
        assert [fila["codigo"] for fila in clases.listar(conn)] == [
            "ACTUAL",
            "SIN_FECHAS",
        ]
        assert clases.disponible(conn, "ACTUAL") == "ACTUAL"
        assert clases.disponible(conn, "SIN_FECHAS") == "SIN_FECHAS"
        for codigo in ("FUTURA", "VENCIDA", "INACTIVA"):
            assert clases.disponible(conn, codigo) is None
