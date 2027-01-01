"""GOB-I01 (#1020) · Reglas de comités: cada una con su caso admitido y el rechazado."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import date

import pytest

from app.modules.organizacion import comites
from app.modules.organizacion import comites_reglas as reglas
from app.modules.organizacion import gobierno_reglas as gobierno

HOY = date(2026, 12, 30)
ROLES_APARTE = ("CAJERO", "ASESOR", "APROBADOR_CREDITO", "ADMIN", "SUPERVISOR")


def _comite(tipo: str, anios: int | None = 1, id_: int = 1, *incompatibles):
    return reglas.Comite(id_, tipo, anios, frozenset(incompatibles))


def _fila(
    funcion: str = "Vocal",
    persona: str = "cliente:1",
    desde: str = "2026-01-10",
    hasta: str | None = "2027-01-10",
    *,
    id_: int = 0,
    comite: int = 1,
    calidad: str = "Titular",
    **otros,
):
    return reglas.Integrante(
        id=id_,
        id_comite=comite,
        persona=persona,
        funcion=funcion,
        calidad=calidad,
        desde=date.fromisoformat(desde),
        hasta=date.fromisoformat(hasta) if hasta else None,
        **otros,
    )


def _persona(*cargos: str, clave: str = "cliente:1", **otros):
    datos: dict = {
        "es_cliente": clave.startswith("cliente:"),
        "es_personal": False,
        "tenidos": frozenset(cargos),
    }
    return reglas.Persona(
        claves=frozenset({clave}), cargos=frozenset(cargos), **(datos | otros)
    )


def _rechaza(codigo: str, regla, *args) -> None:
    with pytest.raises(reglas.Rechazo) as error:
        regla(*args)
    assert error.value.code == codigo


# --- Período ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tipo", "pedidos", "queda"),
    [
        ("Educacion", None, 1),
        ("Especial", 1, 1),
        ("ResolucionConflictos", None, 1),
        ("BuenGobierno", None, 2),
        ("Elecciones", 3, 3),
        ("Cumplimiento", None, None),
        ("Riesgos", 4, 4),
        ("Control", None, None),
    ],
)
def test_el_periodo_del_comite(tipo, pedidos, queda):
    assert reglas.anios_del_comite(tipo, pedidos) == queda


@pytest.mark.parametrize(
    ("tipo", "pedidos", "codigo"),
    [
        ("Educacion", 2, "PERIODO_NO_ADMITIDO"),
        ("BuenGobierno", 1, "PERIODO_NO_ADMITIDO"),
        ("Control", 1, "PERIODO_NO_ADMITIDO"),
        ("Elecciones", None, "PERIODO_REQUERIDO"),
    ],
)
def test_el_periodo_del_comite_rechazado(tipo, pedidos, codigo):
    _rechaza(codigo, reglas.anios_del_comite, tipo, pedidos)


def test_el_fin_sale_del_periodo_y_no_lo_supera():
    desde = date(2026, 3, 1)
    educacion = _comite("Educacion")
    buen = _comite("BuenGobierno", 2)
    fin = reglas.fin_de_periodo
    assert fin(educacion, "Vocal", "Titular", desde, None) == date(2027, 3, 1)
    assert fin(educacion, "Vocal", "Titular", desde, date(2026, 6, 1)) == date(
        2026, 6, 1
    )
    assert fin(buen, "Socio", "Titular", desde, None) == date(2028, 3, 1)
    # El gerente no tiene fin, ni los cargos de control
    assert fin(buen, "Gerente", "Titular", desde, None) is None
    control = _comite("Control", None)
    assert fin(control, "AuditorInterno", "Titular", desde, None) is None
    riesgos = _comite("Riesgos", None)
    assert fin(riesgos, "Riesgos", "Titular", desde, None) is None
    for comite, funcion, hasta in (
        (educacion, "Vocal", date(2027, 3, 2)),
        (educacion, "Vocal", date(2026, 2, 28)),
        (buen, "Gerente", date(2027, 3, 1)),
        (control, "AuditorInterno", date(2027, 3, 1)),
    ):
        _rechaza("FECHAS_INCOHERENTES", fin, comite, funcion, "Titular", desde, hasta)


def test_el_delegado_necesita_fin_posterior_al_inicio():
    comite = _comite("Cumplimiento", None)
    desde = date(2026, 3, 1)
    fin = reglas.fin_de_periodo
    for hasta in (None, desde):
        _rechaza("FECHAS_INCOHERENTES", fin, comite, "Legal", "Delegado", desde, hasta)
    manana = date(2026, 3, 2)
    assert fin(comite, "Legal", "Delegado", desde, manana) == manana
    delegado = _fila("Legal", desde="2026-03-01", hasta="2026-03-02")
    delegado = replace(delegado, calidad="Delegado")
    assert not delegado.vencido(desde) and delegado.vencido(manana)


@pytest.mark.parametrize("calidad", ["Titular", "Delegado"])
def test_nadie_termina_el_dia_en_que_empieza(calidad):
    desde = date(2026, 3, 1)
    _rechaza(
        "FECHAS_INCOHERENTES",
        reglas.fin_de_periodo,
        _comite("Cumplimiento", None),
        "Legal",
        calidad,
        desde,
        desde,
    )


@pytest.mark.parametrize(
    ("calidad", "desde", "hasta"),
    [
        ("Titular", "2000-01-01", None),
        ("Titular", "2026-12-30", "9999-12-31"),
        ("Delegado", "2026-01-01", "2030-01-01"),
    ],
)
def test_fechas_admitidas(calidad, desde, hasta):
    reglas.exigir_fechas(
        calidad,
        date.fromisoformat(desde),
        date.fromisoformat(hasta) if hasta else None,
        HOY,
    )


@pytest.mark.parametrize(
    ("calidad", "desde", "hasta"),
    [
        ("Titular", "0002-01-01", None),
        ("Titular", "1999-12-31", None),
        ("Titular", "2026-12-31", None),
        ("Titular", "9999-12-31", None),
        ("Delegado", "2026-01-01", "2030-01-02"),
        ("Delegado", "2026-01-01", "9999-12-31"),
    ],
)
def test_fechas_rechazadas(calidad, desde, hasta):
    _rechaza(
        "FECHAS_INCOHERENTES",
        reglas.exigir_fechas,
        calidad,
        date.fromisoformat(desde),
        date.fromisoformat(hasta) if hasta else None,
        HOY,
    )


# --- Función, titular, cupo y puesto ----------------------------------------------------


@pytest.mark.parametrize(
    ("tipo", "funcion", "calidad"),
    [
        ("Educacion", "Vocal", "Titular"),
        ("Elecciones", "Socio", "Suplente"),
        ("Control", "OficialCumplimiento", "Suplente"),
        ("Cumplimiento", "Operaciones", "Delegado"),
    ],
)
def test_funcion_admitida(tipo, funcion, calidad):
    reglas.exigir_funcion(_comite(tipo), funcion, calidad)


@pytest.mark.parametrize(
    ("tipo", "funcion", "calidad"),
    [
        ("Educacion", "Socio", "Titular"),
        ("Educacion", "Vocal", "Suplente"),
        ("Control", "AuditorInterno", "Suplente"),
        ("Riesgos", "Gerente", "Delegado"),
        ("Control", "OficialCumplimiento", "Delegado"),
    ],
)
def test_funcion_no_admitida(tipo, funcion, calidad):
    _rechaza(
        "FUNCION_NO_ADMITIDA", reglas.exigir_funcion, _comite(tipo), funcion, calidad
    )


def test_el_reemplazo_exige_un_titular_de_la_misma_funcion():
    titular = _fila("Socio", "cliente:9", id_=5)
    suplente = _fila("Socio", calidad="Suplente", id_titular=5)
    reglas.exigir_titular(suplente, titular)
    reglas.exigir_titular(_fila(), None)
    _rechaza("DATOS_INCOHERENTES", reglas.exigir_titular, _fila(id_titular=5), titular)
    _rechaza(
        "DATOS_INCOHERENTES",
        reglas.exigir_titular,
        replace(suplente, puesto="Presidente"),
        titular,
    )
    for otro in (
        None,
        replace(titular, funcion="Legal"),
        replace(titular, id_comite=2),
        replace(titular, calidad="Suplente"),
        replace(titular, cese=date(2026, 1, 1)),
        replace(titular, desde=date(2026, 6, 1)),
    ):
        _rechaza("TITULAR_REQUERIDO", reglas.exigir_titular, suplente, otro)


# K-GOB-73
def test_una_comision_especial_la_forman_tres_vocales():
    comite = _comite("Especial")
    tres = [_fila(persona=f"cliente:{n}", id_=n) for n in (1, 2, 3)]
    reglas.exigir_cupo(comite, _fila(), tres[:2])
    _rechaza("CUPO_LLENO", reglas.exigir_cupo, comite, _fila(), tres)
    reglas.exigir_funcion(comite, "Vocal", "Titular")
    _rechaza("FUNCION_NO_ADMITIDA", reglas.exigir_funcion, comite, "Socio", "Titular")
    reglas.exigir_condiciones(
        comite, _fila(), _persona(reglas.VOCAL_VIGILANCIA, reglas.VOCAL)
    )
    _rechaza("REQUIERE_CARGO", reglas.exigir_condiciones, comite, _fila(), _persona())


def test_los_suplentes_son_de_la_persona_titular_no_de_su_fila():
    comite = _comite("Elecciones", 2)
    antes = _fila("Socio", id_=1, cese=date(2026, 1, 1), desde="2024-01-01")
    ahora = _fila("Socio", id_=2)
    suplentes = [
        _fila("Socio", f"cliente:{n}", id_=n, calidad="Suplente", id_titular=1)
        for n in (8, 9)
    ]
    filas = [antes, ahora, *suplentes]
    assert reglas.filas_del_titular(2, filas, {}) == {1, 2}
    otro = _fila("Socio", "cliente:7", calidad="Suplente", id_titular=2)
    _rechaza("CUPO_LLENO", reglas.exigir_cupo, comite, otro, filas)
    avisos = _avisos([comite], filas)
    assert "SUPLENTES_INCOMPLETOS" not in _codigos(avisos)


def test_el_cupo_cuenta_solo_a_quienes_coinciden_en_el_tiempo():
    comite = _comite("Cumplimiento", None)
    antes = _fila("Legal", desde="2026-01-01", id_=1, cese=date(2026, 3, 1))
    despues = _fila("Legal", desde="2026-03-01", id_=2, cese=date(2026, 6, 1))
    largo = _fila("Legal", desde="2026-01-01", hasta=None)
    # Sucesivos: nunca hay más de uno a la vez, así que con dos puestos cabría
    assert reglas._simultaneos(largo, [antes, despues]) == 1
    reglas.exigir_cupo(comite, replace(largo, desde=date(2026, 6, 1)), [antes, despues])
    _rechaza("CUPO_LLENO", reglas.exigir_cupo, comite, largo, [antes, despues])


def test_con_el_periodo_vencido_se_sigue_ocupando_el_puesto():
    comite = _comite("Cumplimiento", None)
    vencido = _fila(
        "Legal", desde="2025-01-01", hasta="2025-06-01", id_=1, puesto="Secretario"
    )
    nuevo = _fila("Legal", puesto="Secretario", persona="cliente:2")
    for regla in (reglas.exigir_cupo, reglas.exigir_puesto):
        # Sin saber que está pendiente: ocupado; sabiéndolo, se dice qué hacer
        codigo = "CUPO_LLENO" if regla is reglas.exigir_cupo else "PUESTO_OCUPADO"
        _rechaza(codigo, regla, comite, nuevo, [vencido])
        _rechaza("SALIDA_PENDIENTE", regla, comite, nuevo, [vencido], frozenset({1}))
        regla(comite, nuevo, [replace(vencido, cese=date(2025, 6, 1))])


def test_se_renueva_solo_la_fila_vencida_de_la_misma_persona_y_funcion():
    nuevo = _fila("Legal", desde="2026-01-10", hasta=None)
    vencida = _fila("Legal", desde="2025-01-10", hasta="2026-01-10", id_=1)
    otras = [
        replace(vencida, id=2, persona="cliente:2"),
        replace(vencida, id=3, funcion="Comercial"),
        replace(vencida, id=4, id_comite=2),
        replace(vencida, id=5, cese=date(2025, 6, 1)),
        replace(vencida, id=6, hasta=date(2026, 1, 11)),
        replace(vencida, id=7, hasta=None),
        replace(vencida, id=8, calidad="Delegado"),
    ]
    assert reglas.por_renovar(nuevo, _persona(), [vencida, *otras]) == [vencida]


def test_elecciones_admite_dos_suplentes_por_titular():
    comite = _comite("Elecciones", 2)
    uno = _fila("Socio", id_=1, calidad="Suplente", id_titular=7)
    dos = replace(uno, id=2)
    nuevo = replace(uno, id=0)
    reglas.exigir_cupo(comite, nuevo, [uno])
    _rechaza("CUPO_LLENO", reglas.exigir_cupo, comite, nuevo, [uno, dos])
    reglas.exigir_cupo(comite, replace(nuevo, id_titular=8), [uno, dos])


def test_no_preside_quien_no_vota_y_en_riesgos_es_secretario_riesgos():
    resolucion = _comite("ResolucionConflictos")
    reglas.exigir_puesto(resolucion, _fila("Socio", puesto="Presidente"), [])
    _rechaza(
        "DATOS_INCOHERENTES",
        reglas.exigir_puesto,
        resolucion,
        _fila("Legal", puesto="Presidente"),
        [],
    )
    riesgos = _comite("Riesgos", None)
    reglas.exigir_puesto(riesgos, _fila("Riesgos", puesto="Secretario"), [])
    _rechaza(
        "DATOS_INCOHERENTES",
        reglas.exigir_puesto,
        riesgos,
        _fila("Gerente", puesto="Secretario"),
        [],
    )


@pytest.mark.parametrize("tipo", ["Cumplimiento", "Riesgos"])
def test_preside_solo_el_vocal_y_el_puesto_es_de_uno(tipo):
    comite = _comite(tipo, None)
    vocal = _fila("VocalAdministracion", puesto="Presidente")
    reglas.exigir_puesto(comite, vocal, [])
    _rechaza(
        "PRESIDE_EL_VOCAL",
        reglas.exigir_puesto,
        comite,
        _fila("Riesgos", puesto="Presidente"),
        [],
    )
    _rechaza(
        "PUESTO_OCUPADO",
        reglas.exigir_puesto,
        comite,
        vocal,
        [replace(vocal, id=3, persona="cliente:2")],
    )


def test_la_misma_persona_no_esta_dos_veces_a_la_vez():
    previo = _fila("Legal", id_=1)
    persona = _persona()
    despues = _fila(desde="2027-01-10", hasta=None)
    salida = replace(previo, cese=date(2027, 1, 10))
    reglas.exigir_una_vez(despues, persona, [salida])
    _rechaza("PERSONA_YA_INTEGRA", reglas.exigir_una_vez, despues, persona, [previo])
    reglas.exigir_una_vez(_fila(comite=2), persona, [previo])
    _rechaza("PERSONA_YA_INTEGRA", reglas.exigir_una_vez, _fila(), persona, [previo])
    # La misma persona como usuario del personal
    enlazada = replace(persona, claves=frozenset({"cliente:1", "usuario:4"}))
    _rechaza(
        "PERSONA_YA_INTEGRA",
        reglas.exigir_una_vez,
        _fila(persona="usuario:4"),
        enlazada,
        [previo],
    )


# --- Condiciones de la persona ---------------------------------------------------------


@pytest.mark.parametrize(
    ("funcion", "cargo"),
    [
        ("VocalAdministracion", reglas.VOCAL_ADMINISTRACION),
        ("VocalVigilancia", reglas.VOCAL_VIGILANCIA),
        ("Gerente", reglas.GERENTE),
        ("Vocal", reglas.VOCAL_ADMINISTRACION),
        ("Vocal", reglas.VOCAL_VIGILANCIA),
    ],
)
def test_la_funcion_exige_el_cargo_vigente(funcion, cargo):
    comite = _comite("BuenGobierno", 2)
    reglas.exigir_condiciones(comite, _fila(funcion), _persona(cargo))
    otro = (
        reglas.VOCAL_VIGILANCIA if cargo != reglas.VOCAL_VIGILANCIA else reglas.GERENTE
    )
    if funcion != "Vocal":
        _rechaza(
            "REQUIERE_CARGO",
            reglas.exigir_condiciones,
            comite,
            _fila(funcion),
            _persona(otro),
        )


def test_la_funcion_de_socio_es_para_un_cliente():
    comite = _comite("ResolucionConflictos")
    reglas.exigir_condiciones(comite, _fila("Socio"), _persona())
    _rechaza(
        "REQUIERE_CLIENTE",
        reglas.exigir_condiciones,
        comite,
        _fila("Socio", "usuario:2"),
        _persona(clave="usuario:2"),
    )


# K-GOB-117, K-GOB-44
@pytest.mark.parametrize(
    "persona",
    [
        _persona(es_personal=True),
        _persona(reglas.GERENTE),
        _persona(reglas.VOCAL),
        _persona(fue_vocal=True),
    ],
)
def test_no_integran_elecciones(persona):
    comite = _comite("Elecciones", 2)
    _rechaza("INCOMPATIBLE", reglas.exigir_condiciones, comite, _fila("Socio"), persona)
    reglas.exigir_condiciones(comite, _fila("Socio"), _persona(reglas.REPRESENTANTE))


@pytest.mark.parametrize("cargo", ["Vocal", "Gerente", "Representante", "Empleado"])
def test_los_incompatibles_configurados(cargo):
    comite = _comite("Cumplimiento", None, 1, cargo)
    persona = _persona(es_personal=True) if cargo == "Empleado" else _persona(cargo)
    _rechaza("INCOMPATIBLE", reglas.exigir_condiciones, comite, _fila("Legal"), persona)
    reglas.exigir_condiciones(comite, _fila("Legal"), _persona())
    reglas.exigir_condiciones(_comite("Cumplimiento", None), _fila("Legal"), persona)


@pytest.mark.parametrize("rol", ROLES_APARTE)
@pytest.mark.parametrize(
    "funcion", ["AdministradorRiesgos", "ResponsableUnidadRiesgos"]
)
def test_quien_administra_riesgos_no_capta_ni_coloca(funcion, rol):
    comite = _comite("Control", None)
    persona = _persona(roles=frozenset({rol}))
    _rechaza(
        "ROL_INCOMPATIBLE",
        reglas.exigir_condiciones,
        comite,
        _fila(funcion),
        persona,
    )
    reglas.exigir_condiciones(
        comite, _fila(funcion), _persona(roles=frozenset({"CONTADOR"}))
    )
    reglas.exigir_condiciones(comite, _fila("AuditorInterno"), persona)


def test_los_roles_de_caja_y_credito_existen():
    from app.core.security.auth import ROLES

    assert reglas.ROLES_CAJA_CREDITO == set(ROLES_APARTE) <= set(ROLES)


@pytest.mark.parametrize("tipo", ["Educacion", "Especial", "ResolucionConflictos"])
def test_tras_dos_periodos_seguidos_no_hay_tercero(tipo):
    comite = _comite(tipo)
    persona = _persona()
    primero = _fila(
        desde="2024-01-10", hasta="2025-01-10", id_=1, cese=date(2025, 1, 10)
    )
    segundo = _fila(
        desde="2025-01-10", hasta="2026-01-10", id_=2, cese=date(2026, 1, 10)
    )
    nuevo = _fila()

    def regla(quien, anteriores):
        reglas.exigir_reeleccion(comite, quien, persona, anteriores, HOY)

    regla(nuevo, [segundo])
    _rechaza("REELECCION_NO_PERMITIDA", regla, nuevo, [primero, segundo])
    # Renunciar no acorta el período; pasado uno completo, vuelve a poder
    renuncia = replace(segundo, cese=date(2025, 2, 1))
    _rechaza("REELECCION_NO_PERMITIDA", regla, nuevo, [primero, renuncia])
    regla(_fila(desde="2027-01-10", hasta="2028-01-10"), [primero, segundo])


def test_un_periodo_alargado_dura_hasta_la_salida_o_hasta_hoy():
    comite = _comite("Educacion")
    persona = _persona()
    primero = _fila(
        desde="2022-01-10", hasta="2023-01-10", id_=1, cese=date(2023, 1, 10)
    )
    segundo = _fila(desde="2023-01-10", hasta="2024-01-10", id_=2)
    nuevo = _fila()
    # Sin salida llega hasta hoy: entre él y el nuevo no pasó ningún período
    _rechaza(
        "REELECCION_NO_PERMITIDA",
        reglas.exigir_reeleccion,
        comite,
        nuevo,
        persona,
        [primero, segundo],
        HOY,
    )
    a_tiempo = replace(segundo, cese=date(2024, 1, 10))
    reglas.exigir_reeleccion(comite, nuevo, persona, [primero, a_tiempo], HOY)


def test_el_secretario_de_cumplimiento_no_es_el_oficial():
    todos = {
        1: _comite("Cumplimiento", None, 1),
        2: _comite("Control", None, 2),
    }
    persona = _persona()
    oficial = _fila("OficialCumplimiento", comite=2, id_=1)
    suplente = replace(oficial, calidad="Suplente")
    secretaria = _fila("Secretaria", id_=2)
    con_puesto = _fila("Legal", puesto="Secretario", id_=3)
    for previo, nuevo in (
        (oficial, secretaria),
        (suplente, con_puesto),
        (secretaria, oficial),
        (con_puesto, suplente),
    ):
        _rechaza(
            "SECRETARIO_INCOMPATIBLE",
            reglas.exigir_secretaria,
            todos,
            nuevo,
            persona,
            [previo],
        )
        reglas.exigir_secretaria(todos, nuevo, _persona(clave="cliente:2"), [previo])
    _rechaza(
        "SECRETARIO_INCOMPATIBLE",
        reglas.exigir_secretaria,
        todos,
        _fila("OficialCumplimiento", puesto="Secretario"),
        persona,
        [],
    )


# --- Cargos en los órganos -------------------------------------------------------------


def _miembro(cargo: str, organo: int = 1, **otros):
    datos = {
        "id": 1,
        "id_organo": organo,
        "id_cliente": 1,
        "cargo": cargo,
        "calidad": "Principal",
        "eleccion": None,
        "desde": date(2024, 1, 1),
        "fin": date(2028, 1, 1),
    }
    return gobierno.Miembro(**(datos | otros))


def test_los_cargos_salen_de_los_organos_en_esa_fecha():
    organos = {
        1: gobierno.Organo(1, gobierno.ADMINISTRACION, None, 4),
        2: gobierno.Organo(2, gobierno.VIGILANCIA, None, 4),
    }
    quien = frozenset({1})

    def cargos(*miembros, fecha=HOY):
        return reglas.cargos_en(miembros, organos, quien, fecha)

    assert cargos(_miembro("Vocal")) == {"Vocal", "VocalAdministracion"}
    assert cargos(_miembro("Vocal", 2)) == {"Vocal", "VocalVigilancia"}
    assert cargos(_miembro("Vocal", calidad="Suplente")) == {"Vocal"}
    assert cargos(_miembro("Gerente")) == {"Gerente"}
    assert cargos(_miembro("GerenteSubrogante")) == set()
    assert cargos(_miembro("Vocal", cese=date(2026, 1, 1))) == set()
    assert cargos(_miembro("Vocal", desde=None)) == set()
    assert cargos(_miembro("Vocal", id_cliente=2)) == set()


def test_los_cargos_incompatibles_cuentan_en_todo_el_intervalo():
    quien = frozenset({1})

    def durante(*miembros):
        return reglas.cargos_durante(miembros, quien, date(2026, 3, 1), HOY)

    despues = _miembro("Gerente", desde=date(2026, 6, 1))
    assert durante(despues) == {"Gerente"}
    assert durante(_miembro("GerenteSubrogante")) == {"Gerente"}
    assert durante(_miembro("Representante", cese=date(2026, 4, 1))) == {
        "Representante"
    }
    assert durante(_miembro("Gerente", cese=date(2026, 3, 1))) == set()
    assert durante(_miembro("Gerente", desde=date(2026, 12, 31))) == set()
    assert reglas.fue_vocal(
        [_miembro("Vocal", desde=date(2026, 6, 1))], quien, date(2026, 3, 1), HOY
    )


def test_el_delegado_queda_sin_titular_salvo_que_este_se_renueve():
    titular = _fila("Legal", id_=1, cese=date(2026, 6, 1))
    delegado = _fila("Legal", "cliente:2", id_=2, calidad="Delegado", id_titular=1)

    def sin_titular(quien, filas, fecha=HOY, claves=None):
        return reglas.delegado_sin_titular(quien, filas, fecha, claves or {})

    assert sin_titular(delegado, [titular, delegado])
    assert not sin_titular(delegado, [titular, delegado], date(2026, 5, 1))
    renovado = _fila("Legal", id_=3, desde="2026-06-01")
    assert not sin_titular(delegado, [titular, renovado])
    # Renovado como usuario del personal, sigue siendo él
    como_usuario = replace(renovado, persona="usuario:4")
    enlace = {"cliente:1": frozenset({"cliente:1", "usuario:4"})}
    assert sin_titular(delegado, [titular, como_usuario])
    assert not sin_titular(delegado, [titular, como_usuario], claves=enlace)
    assert not sin_titular(replace(delegado, calidad="Suplente"), [titular])


def test_fue_vocal_en_el_ano_en_curso_o_los_dos_anteriores():
    quien = frozenset({1})
    reciente = _miembro("Vocal", cese=date(2024, 1, 2))
    antiguo = _miembro("Vocal", desde=date(2020, 1, 1), cese=date(2024, 1, 1))
    assert reglas.fue_vocal([reciente], quien, HOY, HOY)
    assert not reglas.fue_vocal([antiguo], quien, HOY, HOY)
    assert not reglas.fue_vocal([_miembro("Gerente")], quien, HOY, HOY)


# --- Avisos y estado -------------------------------------------------------------------


def _avisos(lista, integrantes=(), segmento=None, sin_cargo=(), no_comprobados=()):
    return reglas.avisos(
        lista,
        list(integrantes),
        frozenset(sin_cargo),
        frozenset(no_comprobados),
        segmento,
        HOY,
    )


def _codigos(avisos):
    return {a.codigo for a in avisos}


def test_avisa_el_incompatible_sobrevenido():
    comite = _comite("Educacion")
    avisos = reglas.avisos(
        [comite], [_fila(id_=1)], frozenset(), frozenset(), None, HOY, frozenset({1})
    )
    assert [a.id_integrante for a in avisos if a.codigo == "INCOMPATIBLE_SOBREVENIDO"]
    assert "INCOMPATIBLE_SOBREVENIDO" not in _codigos(_avisos([comite], [_fila(id_=1)]))


def test_estado_del_integrante():
    i = _fila(hasta="2026-12-29")
    assert reglas.estado(i, False, date(2026, 12, 28)) == "Vigente"
    assert reglas.estado(i, False, date(2026, 12, 29)) == "PeriodoVencido"
    assert reglas.estado(i, False, HOY) == "PeriodoVencido"
    assert reglas.estado(i, True, HOY) == "SinCargo"


def test_avisa_los_comites_que_faltan_y_la_composicion():
    assert [a.parametros["tipo"] for a in _avisos([])] == [
        "Educacion",
        "ResolucionConflictos",
    ]
    comite = _comite("Educacion")
    lista = [comite, _comite("ResolucionConflictos", 1, 2)]
    tres = [_fila(persona=f"cliente:{n}", id_=n) for n in (1, 2, 3)]
    completos = [a for a in _avisos(lista, tres) if a.id_comite == 1]
    assert completos == []
    falta = next(a for a in _avisos(lista, tres, sin_cargo=[3]) if a.id_comite == 1)
    assert falta.parametros == {"funcion": "Vocal", "actual": 2, "minimo": 3}
    assert {"SIN_CARGO", "COMPOSICION_INCOMPLETA"} <= _codigos(
        _avisos(lista, tres, sin_cargo=[3])
    )
    vencido = replace(tres[0], hasta=date(2026, 6, 1))
    assert "PERIODO_VENCIDO" in _codigos(_avisos(lista, [vencido]))


def test_avisa_suplentes_y_empleo_no_comprobado_solo_en_elecciones():
    elecciones = _comite("Elecciones", 2)
    titular = _fila("Socio", id_=1)
    suplentes = [
        _fila("Socio", f"cliente:{n}", id_=n, calidad="Suplente", id_titular=1)
        for n in (2, 3)
    ]
    assert "SUPLENTES_INCOMPLETOS" in _codigos(
        _avisos([elecciones], [titular, suplentes[0]])
    )
    assert "SUPLENTES_INCOMPLETOS" not in _codigos(
        _avisos([elecciones], [titular, *suplentes])
    )
    assert "EMPLEO_NO_COMPROBADO" in _codigos(
        _avisos([elecciones], [titular], no_comprobados=[1])
    )
    assert "EMPLEO_NO_COMPROBADO" not in _codigos(
        _avisos([_comite("Educacion")], [titular], no_comprobados=[1])
    )


@pytest.mark.parametrize(
    ("segmento", "funcion", "codigo"),
    [
        (1, "ResponsableUnidadRiesgos", "RESPONSABLE_UNIDAD_FALTANTE"),
        (2, "ResponsableUnidadRiesgos", "RESPONSABLE_UNIDAD_FALTANTE"),
        (3, "AdministradorRiesgos", "ADMINISTRADOR_RIESGOS_FALTANTE"),
    ],
)
def test_riesgos_segun_el_segmento(segmento, funcion, codigo):
    assert {"COMITE_RIESGOS_FALTANTE", codigo} <= _codigos(_avisos([], (), segmento))
    lista = [_comite("Riesgos", None, 1), _comite("Control", None, 2)]
    cubierto = _fila(funcion, comite=2, hasta=None, id_=1)
    con = _codigos(_avisos(lista, [cubierto], segmento))
    assert not {"COMITE_RIESGOS_FALTANTE", codigo} & con


@pytest.mark.parametrize("segmento", [4, 5, None])
def test_sin_avisos_de_riesgos_en_los_demas_segmentos(segmento):
    assert _codigos(_avisos([], (), segmento)) == {"COMITE_FALTANTE"}


@pytest.mark.parametrize(
    ("historial", "ficha", "esperado"),
    [(2, 4, 2), (None, 4, 4), (None, None, None)],
)
def test_el_segmento_del_historial_manda_sobre_la_ficha(
    monkeypatch, historial, ficha, esperado
):
    monkeypatch.setattr(comites.segmento, "vigente", lambda conn, fecha: historial)
    monkeypatch.setattr(
        comites.repository, "obtener_entidad", lambda conn: {"segmento": ficha}
    )
    assert comites._segmento(None, HOY) == esperado  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("documento", "base"),
    [
        ("0100000009", "0100000009"),
        ("0100000009001", "0100000009"),
        ("  ", None),
        (None, None),
    ],
)
def test_la_cedula_y_su_ruc_son_la_misma_persona(documento, base):
    assert comites._base(documento) == base


def test_sin_directorio_no_se_registra(monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy.exc import OperationalError

    @contextmanager
    def caido():
        raise OperationalError("x", {}, Exception("sin conexión"))
        yield

    class Vacio(list):
        def mappings(self):
            return self

        def all(self):
            return self

    class Conexion:
        @contextmanager
        def begin(self):
            yield

        def execute(self, _consulta):
            return Vacio()

    monkeypatch.setattr(comites, "_directorio", caido)
    with pytest.raises(HTTPException) as error:
        comites._identificar(Conexion(), None, 3)  # type: ignore[arg-type]
    assert error.value.status_code == 503
    with pytest.raises(HTTPException) as error:
        comites._identificar(Conexion(), 1, 3)  # type: ignore[arg-type]
    assert error.value.status_code == 422
