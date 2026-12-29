# 04 · Política de seguridad

## Reporte

- **Interno:** cualquier miembro del equipo abre un issue con la etiqueta `seguridad` (sin datos reales ni secretos en
  el texto) o, si es sensible, avisa directo al responsable de seguridad (`hugo-chicaiza`).
- **Externo:** a la dirección de contacto de seguridad de la institución. Se acusa recibo en **2 días hábiles**.
- Nadie publica el detalle de una vulnerabilidad abierta.

## Severidad

Se usa la puntuación CVSS v3.1 del aviso (dependencias) o la estimación del equipo (hallazgos propios), ajustada por el
contexto: una falla que expone datos C4 (tarjeta, PIN, sesión) sube un nivel.

| Severidad | CVSS | Plazo de corrección | Mientras tanto |
|---|---|---|---|
| Crítica | 9.0 – 10.0 | **7 días** | Mitigación el mismo día (deshabilitar la función, regla en el proxy) |
| Alta | 7.0 – 8.9 | **30 días** | Mitigación si es explotable desde internet |
| Media | 4.0 – 6.9 | **90 días** | — |
| Baja | 0.1 – 3.9 | **180 días** o en la siguiente versión | — |

**Uso en el pipeline de dependencias:** `pip-audit` falla el CI ante cualquier vulnerabilidad de producción del backend; `npm audit`,
según los umbrales de la tabla de controles.
Una excepción solo se acepta con issue `seguridad` que indique la severidad, el motivo (p. ej. sin versión corregida o
no alcanzable) y la fecha límite de esta tabla; vencido el plazo, la excepción se retira y el CI vuelve a fallar.

## Controles del pipeline y qué bloquea (STD-I02)

Controles de cada pull request a `develop` (el análisis dinámico es semanal; datos personales y revisión son manuales).
**Bloquea** significa que no se puede integrar con el control en rojo. «Por activar» es un compromiso de STD-I02.2 que todavía no es obligatorio en la rama protegida.

| Control | Backend | Frontend | Bloquea ante | Estado |
|---|---|---|---|---|
| Formato, lint y tipos | ruff, pyright | ESLint, TypeScript, build | cualquier error | Obligatorio |
| Pruebas y cobertura | pytest con piso que solo sube | Vitest | una prueba que falla; en backend, además, cobertura bajo el piso | Obligatorio |
| Control de acceso y aislamiento | pruebas de autorización, inventario de rutas, fuga entre entidades (sin base de datos) | pruebas de guardas | cualquier fallo (va dentro de las pruebas) | Obligatorio; la fuga contra SQL Server y las rutas aún no ejercidas, por activar |
| Dependencias | pip-audit (OSV) sobre `requirements.txt` | npm audit | backend: cualquier vulnerabilidad en producción; frontend: moderada o más en producción, alta o crítica en todo el árbol, salvo excepciones registradas | Obligatorio |
| Secretos | gitleaks | gitleaks | cualquier secreto en el código o el historial del cambio | Obligatorio |
| Análisis estático | bandit, semgrep, SonarCloud | semgrep, SonarCloud | backend: cualquier hallazgo de bandit, un hallazgo nuevo de semgrep o bandit, o la puerta de calidad de SonarCloud; frontend: cualquier hallazgo de semgrep o la puerta de calidad de SonarCloud | Obligatorio |
| Requisitos con prueba | conteo que solo sube | conteo que solo sube | que el número baje | Backend: obligatorio. Frontend: por activar |
| Datos personales en código y configuración | revisión del pull request | revisión del pull request | dato real de una persona | Por activar (automatizar) |
| Análisis dinámico | por activar | OWASP ZAP semanal, sin bloquear | hallazgo alto antes de publicar | Por activar |
| Revisión de otra persona | rama protegida | rama protegida | sin aprobación registrada | Por activar |

Infraestructura como código: hoy no hay ninguna en los repositorios; si se añade, se analiza antes de integrarla.

### Componentes y dependencias

- Versiones bloqueadas con hash (backend) y `package-lock.json` (frontend), solo desde los índices oficiales.
- Cada ejecución de CI en verde publica la lista de componentes (SBOM).
- Fuentes de vulnerabilidades: OSV, GitHub Advisory Database y avisos de EcuCERT. Se clasifican con la tabla de
  severidad de esta política.
- Lo crítico se corrige en **7 días** y en ningún caso supera un mes desde que sale el parche.
- Las librerías sin vulnerabilidad conocida se actualizan al menos cada trimestre.
- Por activar (STD-I02.2): fallar el CI cuando un componente supera su plazo, excluir código de prueba del artefacto de
  producción y registrar la aprobación de cada alta de acceso a los repositorios.
- Revisión de componentes al menos cada trimestre y antes de cada publicación significativa; lo no usado se elimina.
- Una dependencia sin soporte solo se mantiene con análisis de riesgo y mitigación escritos en un issue `seguridad`.

### Excepciones

- Las aprueba el responsable de seguridad (`hugo-chicaiza`), nunca el autor del cambio que la necesita; si el autor es
  el responsable de seguridad, la aprueba otra persona del equipo.
- Se registran en un issue `seguridad` con control, severidad, motivo y fecha límite según la tabla. Al vencer, se retira.
- No hay excepción para un secreto real: se revoca, se rota y se reescribe el cambio.

### Antes de publicar un canal, API o versión significativa

Análisis estático y dinámico y revisión de dependencias. Se conservan versión, fecha y evidencias **al menos 5 años**
(la retención de los artefactos de CI, de 14 a 90 días, no basta: hay que archivarlos aparte, por activar).

## Tratamiento

1. Confirmar y clasificar (severidad, datos afectados, alcance).
2. Contener (mitigación) y corregir con prueba que reproduzca la falla (regresión).
3. Revisar la corrección (pull request con revisión de una segunda persona en dinero, seguridad, criptografía y
   migraciones) y desplegar.
4. Registrar en el issue: causa, corrección, fechas y evidencia; actualizar inventarios y el modelo de amenazas.

## Aviso a clientes y autoridades

Si un incidente compromete datos de clientes (C3 o C4), el responsable informa a la institución en **24 horas** para que
ella notifique a los titulares y a la autoridad según la LOPDP y la normativa de la SEPS. El equipo entrega el
informe técnico: qué datos, cuántos titulares, desde cuándo, qué se hizo.

## Revisión

Esta política se revisa al final de cada fase (ver [gobierno](07-gobierno.md)) y ante cada incidente.
