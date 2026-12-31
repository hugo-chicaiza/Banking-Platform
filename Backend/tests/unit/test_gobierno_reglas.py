"""GOB-I01 (#1020) · Reglas de períodos, reelección, vacantes y composición, sin base."""

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from starlette.exceptions import HTTPException

from app.modules.organizacion import gobierno as g
from app.modules.organizacion import gobierno_reglas as r
from app.modules.organizacion import socios

INICIO, FIN = date(2022, 3, 10), date(2026, 3, 10)
ADM = r.Organo(1, r.ADMINISTRACION, None, 4)
VIG = r.Organo(2, r.VIGILANCIA, None, 4)
ASA = r.Organo(3, r.ASAMBLEA, "Representantes", 4)
_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_UP = "cooperativa/202612310900_gob_i01_organos.up.sql"


def miembro(id_=1, **cambios) -> r.Miembro:
    return r.Miembro(
        **{
            "id": id_,
            "id_organo": 1,
            "id_cliente": id_,
            "cargo": "Vocal",
            "calidad": "Principal",
            "eleccion": None,
            "desde": INICIO,
            "fin": FIN,
        }
        | cambios
    )


@pytest.mark.parametrize(
    ("fecha", "esperado"),
    [
        (INICIO - timedelta(days=1), "PendienteRegistro"),
        (INICIO, "Vigente"),
        (FIN, "Vigente"),
        (FIN + timedelta(days=1), "EnFuncionesHastaReemplazo"),
    ],
)
def test_estado_en_los_limites_del_periodo(fecha, esperado):
    assert r.estado(INICIO, FIN, None, fecha) == esperado


def test_el_dia_del_cese_ya_no_esta_en_el_cargo():
    m = miembro(cese=date(2024, 5, 1))
    assert m.en_cargo(date(2024, 4, 30)) and not m.en_cargo(date(2024, 5, 1))
    assert not r.visible(m, date(2024, 5, 1))


def test_sin_registro_se_ve_aparte_y_no_cuenta():
    m = miembro(eleccion=INICIO, desde=None, fin=None)
    assert r.estado(m.desde, m.fin, None, FIN) == "PendienteRegistro"
    assert r.visible(m, INICIO) and not m.en_cargo(FIN)
    assert not r.visible(m, INICIO - timedelta(days=1))


def test_sumar_anios_en_bisiesto():
    assert r.sumar_anios(date(2024, 2, 29), 1) == date(2025, 2, 28)
    assert r.sumar_anios(date(2024, 2, 29), 4) == date(2028, 2, 29)


def _periodo(inicio: int, fin: int) -> r.Periodo:
    return r.Periodo(date(inicio, 3, 10), date(fin, 3, 10), 4)


def test_el_tercer_periodo_seguido_no_se_permite():
    dos = [_periodo(2014, 2018), _periodo(2018, 2022)]
    assert r.reeleccion_permitida(_periodo(2018, 2022), dos[:1], True)
    assert not r.reeleccion_permitida(_periodo(2022, 2026), dos, True)
    # Tampoco como suplente
    assert not r.reeleccion_permitida(_periodo(2022, 2026), dos, False)


def test_vuelve_cuando_paso_un_periodo_completo():
    dos = [_periodo(2014, 2018), _periodo(2018, 2022)]
    justo = r.Periodo(date(2026, 3, 10), date(2030, 3, 10), 4)
    antes = r.Periodo(date(2026, 3, 9), date(2030, 3, 9), 4)
    assert r.reeleccion_permitida(justo, dos, True)
    assert not r.reeleccion_permitida(antes, dos, True)


def test_renunciar_no_acorta_el_periodo():
    m = miembro(cese=date(2022, 6, 1))
    assert r.periodo(m, 4, FIN).fin == FIN


@pytest.mark.parametrize(
    "cambios", [{"calidad": "Suplente"}, {"completa": True}, {"cargo": "Representante"}]
)
def test_lo_que_no_cuenta_como_periodo(cambios):
    assert r.cuenta_periodo(miembro())
    assert not r.cuenta_periodo(miembro(**cambios))


def test_cesar_el_mismo_dia_en_que_empezo_no_es_un_periodo():
    assert not r.cuenta_periodo(miembro(cese=INICIO))
    assert r.cuenta_periodo(miembro(cese=INICIO + timedelta(days=1)))


def test_el_descanso_corre_desde_el_fin_mas_tardio_y_dura_el_periodo_mas_largo():
    largo = r.Periodo(date(2018, 1, 1), date(2022, 1, 1), 4)
    dentro = r.Periodo(date(2018, 7, 1), date(2019, 7, 1), 1)
    despues = r.Periodo(date(2022, 1, 1), date(2023, 1, 1), 1)

    def vuelve(anio: int, otro: r.Periodo) -> bool:
        nuevo = r.Periodo(date(anio, 1, 1), date(anio + 4, 1, 1), 4)
        return r.reeleccion_permitida(nuevo, [largo, otro], True)

    assert not vuelve(2021, dentro) and not vuelve(2025, dentro)
    assert vuelve(2026, dentro)
    assert not vuelve(2024, despues) and not vuelve(2026, despues)
    assert vuelve(2027, despues)


def test_completar_hereda_el_fin_y_el_reemplazo_del_consejo_dura_30_dias():
    origen = miembro(cese=date(2024, 5, 1), causa="Renuncia")
    dia = date(2024, 5, 10)
    datos = (dia, ADM, "Vocal", "Principal")
    assert r.fin_de_periodo(*datos, True, origen) == (FIN, False)
    assert r.fin_de_periodo(*datos, False, origen) == (date(2024, 6, 9), True)
    # Nunca más allá del período del titular
    casi = FIN - timedelta(days=5)
    assert r.fin_de_periodo(casi, ADM, "Vocal", "Principal", False, origen) == (
        FIN,
        True,
    )
    assert r.fin_de_periodo(*datos, False, None) == (date(2028, 5, 10), False)


def test_asume_su_suplente_registrado():
    cese = date(2024, 5, 1)
    cesado = miembro(cese=cese, causa="InasistenciaInjustificada")
    suyo = miembro(2, calidad="Suplente", id_principal=1)
    ajeno = miembro(3, calidad="Suplente", id_principal=9)
    pendiente = miembro(4, calidad="Suplente", id_principal=1, desde=None, fin=None)
    assert r.suplente_que_asume(cesado, [ajeno, pendiente, suyo], cese) is suyo
    assert r.suplente_que_asume(cesado, [ajeno, pendiente], cese) is None
    vencido = miembro(cese=FIN, causa="FinPeriodo")
    assert r.suplente_que_asume(vencido, [suyo], FIN) is None


def test_el_suplente_registrado_tras_el_cese_asume_si_queda_periodo():
    cesado = miembro(cese=date(2024, 5, 1), causa="Renuncia")
    tarde = miembro(2, calidad="Suplente", id_principal=1, desde=date(2024, 5, 9))
    antes = miembro(3, calidad="Suplente", id_principal=1)
    vencido = miembro(4, calidad="Suplente", id_principal=1, desde=FIN)
    assert r.suplente_que_asume(cesado, [tarde], date(2024, 5, 1)) is tarde
    assert r.suplente_que_asume(cesado, [tarde, antes], date(2024, 5, 1)) is antes
    assert r.suplente_que_asume(cesado, [vencido], date(2024, 5, 1)) is None


def test_un_temporal_vencido_no_cubre_la_vacante():
    cesado = miembro(cese=date(2024, 5, 1), causa="Renuncia")
    limite = date(2024, 6, 9)
    temporal = miembro(
        2, id_origen=1, desde=date(2024, 5, 10), fin=limite, completa=True
    )
    todos = [cesado, temporal]
    assert r.vacantes(todos, limite) == []
    assert r.vacantes(todos, limite + timedelta(days=1)) == [cesado]
    assert r.vacantes(todos, FIN) == []
    # Quien lo reemplaza cubre la plaza, elija a uno o al otro
    for origen in (1, 2):
        nuevo = miembro(3, id_origen=origen, desde=date(2024, 7, 1), completa=True)
        assert r.vacantes([*todos, nuevo], date(2024, 7, 1)) == []


def test_una_plaza_vacante_avisa_una_vez_por_el_ultimo_que_la_dejo():
    cesado = miembro(cese=date(2024, 5, 1), causa="Renuncia")
    datos = {"id_origen": 1, "completa": True, "causa": "Renuncia"}
    segundo = miembro(2, desde=date(2024, 5, 10), cese=date(2024, 6, 1), **datos)
    assert r.vacantes([cesado, segundo], date(2024, 6, 1)) == [segundo]
    # Con otro en el cargo tampoco queda vacante la salida del segundo
    tercero = miembro(3, id_origen=1, desde=date(2024, 6, 5), completa=True)
    assert r.vacantes([cesado, segundo, tercero], date(2024, 6, 5)) == []


def test_la_vacante_dura_hasta_el_reemplazo_o_el_fin_del_periodo():
    cese = date(2024, 5, 1)
    cesado = miembro(cese=cese, causa="Renuncia")
    otro = miembro(2, id_origen=1, desde=date(2024, 5, 10), completa=True)
    assert r.vacantes([cesado], cese) == [cesado]
    assert r.vacantes([cesado], cese - timedelta(days=1)) == []
    assert r.vacantes([cesado, otro], date(2024, 5, 9)) == [cesado]
    assert r.vacantes([cesado, otro], date(2024, 5, 10)) == []
    assert r.vacantes([cesado], FIN) == []


@pytest.mark.parametrize(
    ("socios_", "rango"), [(1, (3, 7)), (1000, (3, 7)), (1001, (5, 9))]
)
def test_rango_de_administracion_por_numero_de_socios(socios_, rango):
    assert r.rango_administracion(socios_) == rango


def _codigos(organos, miembros, socios_):
    return [
        a.codigo for a in r.avisos_de_composicion(organos, miembros, socios_, INICIO)
    ]


def _con_suplente(cuantos: int, id_organo: int = 1) -> list[r.Miembro]:
    return [miembro(i, id_organo=id_organo) for i in range(1, cuantos + 1)] + [
        miembro(100 + i, id_organo=id_organo, calidad="Suplente", id_principal=i)
        for i in range(1, cuantos + 1)
    ]


@pytest.mark.parametrize(
    ("organo", "cuantos", "socios_", "esperado"),
    [
        (ADM, 3, 200, []),
        (ADM, 7, 200, []),
        (ADM, 1, 200, ["VOCALES_FUERA_DE_RANGO"]),
        (ADM, 4, 200, ["VOCALES_NUMERO_PAR"]),
        (ADM, 9, 200, ["VOCALES_FUERA_DE_RANGO"]),
        (VIG, 2, 200, ["VOCALES_FUERA_DE_RANGO"]),
        # Vigilancia admite número par
        (VIG, 4, 200, []),
        (VIG, 5, 200, []),
        (VIG, 6, 200, ["VOCALES_FUERA_DE_RANGO"]),
    ],
)
def test_numero_de_vocales(organo, cuantos, socios_, esperado):
    assert _codigos([organo], _con_suplente(cuantos, organo.id), socios_) == esperado


def test_administracion_con_mas_de_mil_socios():
    representantes = [
        miembro(500 + i, id_organo=3, cargo="Representante") for i in range(30)
    ]
    organos = [ADM, ASA]
    tres, cinco = _con_suplente(3), _con_suplente(5)
    assert _codigos(organos, [*tres, *representantes], 1000) == []
    assert _codigos(organos, [*tres, *representantes], 1001) == [
        "VOCALES_FUERA_DE_RANGO"
    ]
    assert _codigos(organos, [*cinco, *representantes], 1001) == []


@pytest.mark.parametrize(
    ("socios_", "cuantos", "avisa"),
    [
        (200, 0, False),
        (201, 0, True),
        (201, 29, True),
        (201, 30, False),
        (201, 100, False),
        (201, 101, True),
    ],
)
def test_numero_de_representantes(socios_, cuantos, avisa):
    miembros = [
        miembro(i, id_organo=3, cargo="Representante") for i in range(1, cuantos + 1)
    ]
    assert _codigos([ASA], miembros, socios_) == (
        ["REPRESENTANTES_FUERA_DE_RANGO"] if avisa else []
    )


def test_principal_sin_suplente_avisa_con_su_id():
    m = _con_suplente(3)[:-1]
    [aviso] = r.avisos_de_composicion([ADM], m, 1, INICIO)
    assert (aviso.codigo, aviso.id_miembro) == ("PRINCIPAL_SIN_SUPLENTE", 3)


@pytest.mark.parametrize(
    ("activacion", "dia"),
    [
        (None, None),
        # La base guarda UTC: a las 04:59 en Ecuador todavía es el día anterior
        (datetime(2024, 1, 2, 4, 59), date(2024, 1, 1)),
        (datetime(2024, 1, 2, 5, 0), date(2024, 1, 2)),
    ],
)
def test_desde_cuando_es_socio(activacion, dia):
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = activacion
    assert socios.socio_desde(conn, 9) == dia


def _puesto(id_: int, desde: date, hasta: date | None, **cambios) -> g._Dignidad:
    datos = {"id_organo": 1, "id_cliente": 1, "id_miembro": 1, "dignidad": "Presidente"}
    return g._Dignidad(id=id_, desde=desde, hasta=hasta, version=1, **(datos | cambios))


@pytest.mark.parametrize(
    ("dias", "id_miembro", "anteriores"),
    [(0, 1, 0), (1, 1, 1), (0, 7, 1)],
)
def test_solo_la_misma_designacion_seguida_no_cuenta_como_reeleccion(
    dias, id_miembro, anteriores
):
    corte = date(2023, 1, 10)
    primera = _puesto(1, INICIO, corte, id_miembro=id_miembro)
    # Una designación equivocada del mismo día no rompe la continuidad
    vacia = _puesto(2, corte, corte)
    actual = _puesto(3, corte + timedelta(days=dias), None)
    propio, otras = g._serie_del_puesto([primera, vacia, actual], actual, 4)
    assert len(otras) == anteriores
    assert propio.inicio == (actual.desde if anteriores else INICIO)


def test_quien_asumio_se_distingue_de_un_alta():
    asumido = miembro(2, id_origen=1, completa=True)
    assert asumido.asumio
    assert not miembro(2, id_origen=1, completa=True, eleccion=INICIO).asumio
    assert not miembro(2, completa=True, historico=True).asumio
    assert not miembro(2, id_origen=1, cargo="Gerente").asumio
    # Sus suplentes vuelven al titular; quien lo reemplazó sí impide anularlo
    suplente = miembro(3, calidad="Suplente", id_principal=2)
    g._exigir_anulable(asumido, [suplente], [])
    for impide in (miembro(3, id_origen=2), None):
        puestos = [] if impide else [_puesto(1, INICIO, None, id_miembro=2)]
        with pytest.raises(HTTPException):
            g._exigir_anulable(asumido, [impide] if impide else [], puestos)


def test_no_se_reabre_a_quien_es_secretario_sin_ser_vocal():
    cesado = miembro(cese=date(2024, 5, 1), causa="Otra")
    datos = {"id_miembro": None, "dignidad": "Secretario"}
    inicio, fin = date(2024, 6, 1), date(2024, 7, 1)
    with pytest.raises(HTTPException):
        g._exigir_reabrible(cesado, [], [_puesto(1, inicio, None, **datos)])
    for otra in ({"id_cliente": 9}, {"id_organo": 2}):
        g._exigir_reabrible(cesado, [], [_puesto(1, inicio, None, **datos | otra)])
    g._exigir_reabrible(cesado, [], [_puesto(1, inicio, fin, **datos)])


@pytest.mark.parametrize(("cliente", "cruza"), [(1, True), (2, False)])
def test_dos_puestos_de_la_misma_persona_no_se_cruzan(cliente, cruza):
    otro = _puesto(1, INICIO, FIN, dignidad="Vicepresidente", id_cliente=cliente)
    nueva = _puesto(0, date(2023, 1, 1), date(2024, 1, 1))
    conn, usuario = MagicMock(), MagicMock()
    usuario.interno.return_value = 1
    if cruza:
        with pytest.raises(HTTPException) as error:
            g._designar(conn, [otro], nueva, usuario, "RES-1")
        assert error.value.status_code == 422
        conn.execute.assert_not_called()
    else:
        g._designar(conn, [otro], nueva, usuario, "RES-1")
        conn.execute.assert_called_once()


def test_la_migracion_separa_entidades_y_no_concede_borrar():
    sql = (_MIGRACIONES / _UP).read_text(encoding="ascii")
    for tabla in ("OrganoGobierno", "MiembroGobierno", "DignidadGobierno"):
        assert f"DF_{tabla}_IdEntidad" in sql
        assert f"PK_{tabla} PRIMARY KEY (IdEntidad," in sql
        for predicado in ("FILTER", "BLOCK"):
            assert re.search(
                rf"ADD {predicado} PREDICATE \S+ ON Organizacion\.{tabla}\b", sql
            )
    referencias = re.findall(r"FOREIGN KEY \(([^)]*)\)", sql)
    assert len(referencias) == 8
    assert all("IdEntidad" in c for c in referencias)
    assert not re.search(r"GRANT[^;]*DELETE", sql)
