from app.modules.auditoria import service


def test_descripcion_enmascara_id_del_proveedor_y_humaniza():
    t = service._legible(
        "alertas usuario=user_01ABCDEFGH1234 consulta=historial-estados"
    )
    assert t is not None
    assert "user_01" not in t and "1234" in t
    assert "consulta: historial estados" in t and "usuario: " in t


def test_descripcion_vacia():
    assert service._legible(None) is None
