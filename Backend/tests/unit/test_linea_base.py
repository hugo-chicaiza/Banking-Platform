from scripts import linea_base as lb


def test_el_guion_no_fija_la_base_ni_rutas():
    guion = (
        ':setvar DatabaseName "origen"\n:setvar DefaultDataPath "/var/x"\n'
        ':setvar __IsSqlCmdEnabled "True"\nUSE [$(DatabaseName)];\n'
    )
    assert lb.guion_aplicable(guion) == (
        ':setvar __IsSqlCmdEnabled "True"\nUSE [$(DatabaseName)];\n'
    )


def test_lee_las_diferencias_del_informe():
    informe = (
        '<DeploymentReport xmlns="urn:x"><Operations><Operation Name="Create">'
        '<Item Value="[a].[b]" Type="SqlTable"/></Operation></Operations>'
        "</DeploymentReport>"
    )
    assert lb.diferencias(informe) == ["Create SqlTable [a].[b]"]
    assert lb.diferencias('<DeploymentReport xmlns="urn:x"/>') == []


def test_el_inventario_da_grupo_y_motivo():
    (esquema, tabla), motivo = next(iter(lb.NO_PROPIAS.items()))
    texto = lb.inventario(
        {"cooperativa": [("A", "Uno", "Propia"), (esquema, tabla, "Común")]}
    )
    assert "| `A.Uno` | Propia | Datos de cada cooperativa |" in texto
    assert f"| `{esquema}.{tabla}` | Común | {motivo} |" in texto
