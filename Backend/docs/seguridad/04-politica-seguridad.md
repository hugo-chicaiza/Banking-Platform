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

**Uso en el pipeline de dependencias (regla igual en ambos repositorios, `plazos.py`):** `pip-audit` bloquea cualquier
vulnerabilidad del backend; `npm audit`, según los umbrales de la tabla de controles y además cualquier aviso publicado
hace más que su plazo. Una excepción lleva **issue** `seguridad`, **severidad** y **fecha límite**, que no pasa de la
publicación del aviso más el plazo de esta tabla; con ella un aviso sin parche queda exceptuado hasta esa fecha, y
vencida, el CI vuelve a bloquear. Se escriben en `.github/excepciones-dependencias.json` (backend) o `audit-ci.jsonc`
(frontend): `"notes": "#123 severidad=alta motivo"`, `"expiry": "AAAA-MM-DD"`.

## Controles del pipeline y qué bloquea (STD-I02)

Controles de cada pull request a `develop`. La revisión de otra persona se exige en `main` y `master`, no en `develop`.
**Bloquea** significa que no se puede integrar con el control en rojo. «Por activar» es un compromiso de STD-I02.2 que todavía no es obligatorio en la rama protegida.

| Control | Backend | Frontend | Bloquea ante | Estado |
|---|---|---|---|---|
| Artefacto de producción | `.github/empaquetar.py` (prueba en pytest) | `verificar-artefacto.mjs` sobre `dist` | pruebas, scripts, documentación, ejemplos, o rutas y pantallas de simuladores y laboratorios en lo que se publica | Obligatorio; el código simulado que sigue dentro de módulos de negocio, por separar |
| Formato, lint y tipos | ruff, pyright | ESLint, TypeScript, build | cualquier error | Obligatorio |
| Pruebas y cobertura | pytest con piso que solo sube | Vitest | una prueba que falla; en backend, además, cobertura bajo el piso | Obligatorio |
| Control de acceso y aislamiento | pruebas de autorización, inventario de rutas, fuga entre entidades (sin base de datos) | pruebas de guardas | cualquier fallo (va dentro de las pruebas) | Obligatorio; la fuga contra SQL Server y las rutas aún no ejercidas, por activar |
| Dependencias | pip-audit (OSV) sobre `requirements.txt` y `requirements-dev.txt` | npm audit (audit-ci) y plazos | backend: cualquier vulnerabilidad sin excepción vigente; frontend: moderada o más en producción, alta o crítica en todo el árbol sin excepción vigente, o aviso publicado hace más que su plazo; en ambos, excepción incompleta o vencida | Obligatorio |
| Secretos | gitleaks y control de contraseñas | igual | cualquier secreto que detecte gitleaks en el historial; en las líneas nuevas, contraseña escrita en cadena de conexión, `sqlcmd`, `SQLCMDPASSWORD`, `PGPASSWORD`, URI de MongoDB o PostgreSQL, o `CREATE`/`ALTER` de usuario o login | Obligatorio |
| Análisis estático | bandit, semgrep, SonarCloud | semgrep, SonarCloud | backend: cualquier hallazgo de bandit, un hallazgo nuevo de semgrep o bandit, o la puerta de calidad de SonarCloud; frontend: cualquier hallazgo de semgrep o la puerta de calidad de SonarCloud | Obligatorio |
| Requisitos con prueba | conteo que solo sube | conteo que solo sube | que el número baje | Backend: obligatorio. Frontend: por activar |
| Datos personales en código y configuración | cédula, RUC de persona y tarjeta en las líneas que agrega el cambio | igual | un número con dígito verificador válido que no estaba en `develop`; no detecta nombres, correos ni teléfonos | Obligatorio |
| Análisis dinámico | OWASP ZAP sobre el contrato del artefacto de producción, sin sesión y sin base | OWASP ZAP sobre el build, solo en el pull request; semanal sobre la preview | hallazgo alto o sin riesgo declarado | Obligatorio en el pull request; el semanal no bloquea por hallazgos hasta que el cambio llegue a `master`; las rutas detrás del inicio de sesión, por activar |
| Revisión de otra persona | rama protegida | rama protegida | sin aprobación registrada en `main`/`master` | Obligatorio en `main`/`master`; en `develop` no se exige (decisión aceptada) |

Infraestructura como código: no hay ninguna de despliegue. Existe `Backend/compose.archivos.local.yml`, solo para
desarrollo local, que hoy no se analiza; si se añade infraestructura de despliegue, se analiza antes de integrarla.

### Componentes y dependencias

- Versiones bloqueadas con hash (backend) y `package-lock.json` (frontend), desde los índices oficiales, salvo Pillow:
  se instala desde una URL de este repositorio, con hash (ver `Backend/vendor/pillow/README.md`).
- Cada ejecución de CI en verde publica la lista de componentes (SBOM).
- Procedencia: al publicar se firma con la identidad del flujo (atestación de GitHub, registro público de Sigstore)
  el paquete y su SBOM. En el backend es el mismo contenido que se despliega (`paquete.tar`). El frontend lo publica
  Cloudflare con su propia construcción, así que se atesta el build del CI del mismo commit, no los bytes publicados.
  El despliegue no depende de la atestación: en desarrollo un fallo no marca la ejecución; en `main`/`master` la deja
  en rojo y se repite antes de dar por cerrada la publicación. Se verifica con
  `gh attestation verify <archivo> --repo <dueño>/<repositorio> --source-ref refs/heads/<rama> --signer-workflow
  <dueño>/<repositorio>/.github/workflows/<flujo>` (rama `main` o `develop` y flujo `atestacion.yml` en el backend;
  `master` o `develop` y `ci-calidad-y-seguridad.yml` en el frontend). Sin esas dos opciones se aceptaría una firma de
  cualquier rama o flujo del repositorio. Para el SBOM se añade `--predicate-type https://cyclonedx.org/bom`.
- Fuentes de vulnerabilidades: OSV, GitHub Advisory Database y avisos de EcuCERT. Se clasifican con la tabla de
  severidad de esta política.
- Lo crítico se corrige en **7 días** y en ningún caso supera un mes desde que sale el parche.
- Las librerías sin vulnerabilidad conocida se actualizan al menos cada trimestre.
- Por separar del artefacto (hoy apagado por `app_env` o por bandera): HSM simulado, buró de crédito simulado,
  simulador de avisos y las funciones de PIN de prueba de tarjetas.
- Un dato inventado que el control de datos personales confunda con uno real se marca en la línea con `dato-sintetico`.
- Revisión de componentes al menos cada trimestre y antes de cada publicación significativa; lo no usado se elimina.
- Una dependencia sin soporte solo se mantiene con análisis de riesgo y mitigación escritos en un issue `seguridad`.

### Alcance aceptado

Decisiones y coberturas parciales que el responsable de seguridad acepta a sabiendas:

- `develop` no exige aprobación de otra persona; la revisión se exige en `main` y `master`.
- El análisis dinámico no inicia sesión: no prueba lo que hay detrás del inicio de sesión ni las rutas que usan la base.
- El frontend publicado se reconstruye en Cloudflare: su atestación identifica el build del CI, no lo publicado.
- Parte del código simulado vive dentro de módulos de negocio y llega a producción apagado (lista en «Componentes y
  dependencias»).
- El control de datos personales reconoce cédula, RUC de persona natural, tarjeta y correo fuera de los dominios de
  ejemplo o reservados (en archivos de pruebas admite además `correo.ec`, `correo.com` y `ejemplo.com`); no nombres (uno inventado y uno real tienen la misma forma) ni teléfonos.
- La búsqueda de código temporal o sospechoso antes de entregar solo aplica si la institución contrata el servicio
  de tarjetas.
- Por activar: registrar, fuera del repositorio, la aprobación de cada alta de acceso a los repositorios.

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
