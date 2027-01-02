# Matriz de módulos y requisitos

Base de trabajo de [STD-I06 #917](https://github.com/hugo-chicaiza/Banking-Platform/issues/917) y [STD-I06.1 #918](https://github.com/hugo-chicaiza/Banking-Platform/issues/918). Las filas siguen la fecha de arranque de `SPRINT-Planned.txt` y enlazan con los módulos de GitHub. A todas las filas programadas les corresponden los [controles comunes y sus verificaciones](controles-comunes-modulos.md). Los identificadores específicos se localizan en el índice del módulo y el cruce de fuentes de Enquo Estándares 1.0.0.

El calendario identifica 39 módulos programados. GitHub también registra SEC como una iniciativa transversal cerrada fuera de planificación. Los criterios de #917 y #918 mencionan 36 módulos, cifra anterior al calendario vigente. La matriz cubre los 39 módulos programados y añade la fila de Comercio exterior, que no está entre ellos y no se programa: 40 filas.

| Arranque | Módulo | Servicio y dependencias de planificación | Control específico o común | PCI Secure SLC |
| --- | --- | --- | --- | --- |
| 2026-12-25 | [AIS](https://github.com/hugo-chicaiza/Banking-Platform/issues/974) | Contexto de entidad para sesiones y almacenamiento. SEG, SQL, documentos. | `K-ACC-49` | Compartido |
| 2026-12-28 | [NOT](https://github.com/hugo-chicaiza/Banking-Platform/issues/834) | Avisos y alertas. SEG, CAN, proveedor de mensajería. | `K-CAN-20` | Evaluar |
| 2026-12-28 | [PAR](https://github.com/hugo-chicaiza/Banking-Platform/issues/855) | Catálogos, oficinas y parámetros. AIS, SEG, fuentes oficiales. | `K-CAN-74`, `K-CTB-01` | Compartido |
| 2026-12-28 | [SEG](https://github.com/hugo-chicaiza/Banking-Platform/issues/1051) | Identidad, sesión, permisos y auditoría. AIS, WorkOS. | `K-ACC-01`, `K-ACC-47` | Compartido |
| 2026-12-28 | [STD](https://github.com/hugo-chicaiza/Banking-Platform/issues/898) | Índice normativo, evidencias y pipeline. SEG, repositorios, CI. | `K-DES-22`, `K-DES-51`, `K-GOB-82` | Ciclo de vida |
| 2026-12-31 | [BPM](https://github.com/hugo-chicaiza/Banking-Platform/issues/1097) | Flujos y segregación. AIS, SEG, PAR. | `K-ACC-75` | Compartido |
| 2026-12-31 | [CLI](https://github.com/hugo-chicaiza/Banking-Platform/issues/926) | Identificación y representación. AIS, SEG, INT, DOC. | `K-ACC-56`, `K-CAN-03` | Evaluar |
| 2026-12-31 | [GOB](https://github.com/hugo-chicaiza/Banking-Platform/issues/1018) | Aportaciones y gestión de gobierno. CLI, CON, BPM. | `K-CTB-108`, `K-CTB-109` | Evaluar |
| 2027-01-05 | [CAJ](https://github.com/hugo-chicaiza/Banking-Platform/issues/1125) | Jornada, efectivo y caja. SEG, PAR, CAP, CON. | `K-CAN-74` | Compartido |
| 2027-01-11 | [DOC](https://github.com/hugo-chicaiza/Banking-Platform/issues/1281) | Archivo documental. AIS, SEG, almacenamiento, FIR. | `K-CAN-48` | Evaluar |
| 2027-01-11 | [GAR](https://github.com/hugo-chicaiza/Banking-Platform/issues/1155) | Garantías y su estado. CLI, ORI, CAR, CON. | `K-CTB-46`, `K-CTB-55` | Evaluar |
| 2027-01-11 | [INT](https://github.com/hugo-chicaiza/Banking-Platform/issues/1195) | Conectores y contratos. SEG, PAR, proveedores autorizados. | `K-ACC-39`, `K-PRV-40` | Compartido |
| 2027-01-11 | [OPE](https://github.com/hugo-chicaiza/Banking-Platform/issues/1303) | Procesos operativos, cierres y recuperación. CAJ, CON, RIE, ejecutor. | `K-CTB-84`, `K-CAN-49` | Compartido |
| 2027-01-11 | [PRO](https://github.com/hugo-chicaiza/Banking-Platform/issues/1366) | Productos, tasas y tarifas. PAR, BPM, CON. | `K-CAP-03`, `K-CAP-10` | Evaluar |
| 2027-01-14 | [CAP](https://github.com/hugo-chicaiza/Banking-Platform/issues/1322) | Cuentas, saldos y ahorros. CLI, PRO, CAJ, CON. | `K-ACC-75`, `K-CAN-18` | Compartido |
| 2027-01-14 | [DPF](https://github.com/hugo-chicaiza/Banking-Platform/issues/1216) | Depósitos, capitalización y vencimientos. CLI, PRO, CAP, CON. | `K-CAP-02`, `K-CAP-06` | Evaluar |
| 2027-01-14 | [ORI](https://github.com/hugo-chicaiza/Banking-Platform/issues/1404) | Solicitudes y desembolsos. CLI, BPM, PRO, GAR, CON. | `K-ACC-75`, `K-CNS-03` | Evaluar |
| 2027-01-19 | [TAR](https://github.com/hugo-chicaiza/Banking-Platform/issues/1248) | Tarjetas y cajeros. SEG, CAP, INT, redes y HSM según contrato. | `K-ACC-49`, `K-TAR-83` | Pago o tarjeta |
| 2027-01-25 | [CAR](https://github.com/hugo-chicaiza/Banking-Platform/issues/1584) | Saldos, cartera y pagos de crédito. ORI, PAG, CON. | `K-CNS-26` | Evaluar |
| 2027-01-25 | [CON](https://github.com/hugo-chicaiza/Banking-Platform/issues/1663) | Mayor, asientos y conciliación. OPE, CAJ, CAP, CAR, PAG. | `K-CTB-01`, `K-PRV-40` | Compartido |
| 2027-01-25 | [ONB](https://github.com/hugo-chicaiza/Banking-Platform/issues/1691) | Alta digital. CLI, SEG, INT, identidad externa según contrato. | `K-DAT-89`, `K-ACC-55` | Evaluar |
| 2027-01-25 | [PAG](https://github.com/hugo-chicaiza/Banking-Platform/issues/1477) | Pagos, transferencias y conciliación. CAP, CON, INT, red de pagos. | `K-ACC-72`, `K-CAN-02` | Pago o tarjeta |
| 2027-01-25 | [RIE](https://github.com/hugo-chicaiza/Banking-Platform/issues/1525) | Incidentes, continuidad y gestión de riesgo. SEG, OPE, CAN. | `K-ACC-51`, [STD-I04](indice-canales-riesgo-continuidad.md) | Compartido |
| 2027-01-27 | [DAT](https://github.com/hugo-chicaiza/Banking-Platform/issues/1551) | Información y analítica. AIS, CLI y orígenes de datos del alcance. | `K-DAT-01`, `K-DAT-42` | Evaluar |
| 2027-02-04 | [CAN](https://github.com/hugo-chicaiza/Banking-Platform/issues/1720) | Acceso del socio a operaciones. SEG, CAP, PAG, TAR, NOT. | `K-ACC-03`, [STD-I04](indice-canales-riesgo-continuidad.md) | Pago o tarjeta |
| 2027-02-04 | [DEMO](https://github.com/hugo-chicaiza/Banking-Platform/issues/1913) | Demostración con datos sintéticos. Entornos QA y módulos del guion. | Solo controles comunes | Evaluar |
| 2027-02-04 | [FRA](https://github.com/hugo-chicaiza/Banking-Platform/issues/1763) | Detección, alertas y gestión de riesgo de fraude. CAN, SEG, NOT, RIE. | `K-ACC-71`, [STD-I04](indice-canales-riesgo-continuidad.md) | Compartido |
| 2027-02-04 | [INV](https://github.com/hugo-chicaiza/Banking-Platform/issues/1925) | Inversiones y valoración. TES, CON, RIE. | `K-CTB-18`, `K-CTB-19` | Evaluar |
| 2027-02-04 | [MIG](https://github.com/hugo-chicaiza/Banking-Platform/issues/1831) | Transición, copias y reconciliación. AIS, DAT, INT, CON. | `K-DAT-10`, `K-DAT-12` | Evaluar |
| 2027-02-04 | [PLA](https://github.com/hugo-chicaiza/Banking-Platform/issues/1870) | Monitoreo y reportes reservados. CLI, DAT, REG, RIE. | `K-ACC-50` | Evaluar |
| 2027-02-15 | [NFU](https://github.com/hugo-chicaiza/Banking-Platform/issues/1799) | Disponibilidad, monitoreo y mantenimiento. OPE, SEG, RIE, infraestructura. | `K-CAN-49`, `K-CAN-53` | Ciclo de vida |
| 2027-02-17 | [FIR](https://github.com/hugo-chicaiza/Banking-Platform/issues/1950) | Firma, identidad y poderes. DOC, CLI, INT. | `K-FIR-02`, `K-FIR-04` | Evaluar |
| 2027-02-22 | [COB](https://github.com/hugo-chicaiza/Banking-Platform/issues/1970) | Gestión de deuda y pagos. CAR, CON, CLI, NOT. | `K-CNS-27`, `K-CAP-34` | Evaluar |
| 2027-02-22 | [CUP](https://github.com/hugo-chicaiza/Banking-Platform/issues/2030) | Líneas y cupos. CLI, PRO, ORI, GOB. | `K-CTB-130` | Evaluar |
| 2027-02-22 | [REG](https://github.com/hugo-chicaiza/Banking-Platform/issues/2006) | Información de control. CON, DAT, PLA, INT. | `K-CAN-51`, [STD-I05](https://github.com/hugo-chicaiza/Banking-Platform/issues/913) | Evaluar |
| 2027-02-22 | [TES](https://github.com/hugo-chicaiza/Banking-Platform/issues/2085) | Liquidez y encaje. CAP, INV, CON. | `K-CAP-04`, `K-CAP-05` | Evaluar |
| 2027-02-23 | [ADM](https://github.com/hugo-chicaiza/Banking-Platform/issues/2063) | Administración del servicio y proveedores. SEG, STD, INT. | `K-CAN-68`, `K-CNS-62` | Ciclo de vida |
| 2027-02-23 | [REC](https://github.com/hugo-chicaiza/Banking-Platform/issues/2113) | Reclamos, identidad y atención. CLI, CAN, NOT. | `K-ACC-54`, `K-CAN-35` | Evaluar |
| 2027-03-01 | [CIE](https://github.com/hugo-chicaiza/Banking-Platform/issues/2132) | Aceptación de integración y cierre. Responsables de cada servicio. | Solo controles comunes | Ciclo de vida |
| No programado | Comercio exterior | Fuera del calendario. Su alcance y mapeo se acuerdan antes de cualquier diseño. | Solo controles comunes | Evaluar |

SEC [#2167](https://github.com/hugo-chicaiza/Banking-Platform/issues/2167) figura fuera del calendario como iniciativa transversal de ASVS 5.0 nivel 3. Comercio exterior queda **no programado**. Cualquier incorporación de esta última actividad exige acordar el alcance y el mapeo antes del diseño.

## Fuentes y evidencia de planificación

- Los controles `K-…` se consultan en el índice del paquete Enquo. [STD-I01](requisitos-sprint-1.md), [STD-I03.1](requisitos-socios-caja.md), [STD-I03.2](requisitos-productos-integraciones-garantias.md) y [STD-I04](indice-canales-riesgo-continuidad.md) documentan fuentes y comprobaciones concretas de los primeros módulos. [STD-I05](https://github.com/hugo-chicaiza/Banking-Platform/issues/913) gestiona el índice de reportes, pagos, tarjetas e identidad.
- «Pago o tarjeta» indica alcance técnico directo a revisar. «Compartido» indica una dependencia que puede entrar en alcance si presta funciones de seguridad, operación o datos al entorno de pagos. «Ciclo de vida» designa tareas de gestión de evidencia. «Evaluar» exige registrar, con Seguridad, si los datos o componentes alcanzan el entorno PCI antes de considerar el requisito aplicable.
- `K-DES-22` y las referencias de origen `PCI SSLC 4-1` y `4-2` se trazan por producto y fase cuando corresponden. En diseño se registra alcance, edición, fuente y control por requisito. En desarrollo se vinculan implementación, prueba y revisión. En publicación se conserva la evidencia de aceptación y en mantenimiento se revisa el alcance cuando cambian dependencias. La correspondencia con la edición aplicable queda registrada por Seguridad. [PCI SSC Secure SLC](https://www.pcisecuritystandards.org/standards/secure-software-lifecycle-secure-slc/)
- `K-GOB-82` vincula la planificación de servicios y dependencias con `GV.OC-03`, `GV.OC-04` y `GV.OC-05`. Por módulo, el responsable valida qué servicio es crítico, quién depende de él y sus dependencias. Para integrar un proveedor o activar un servicio regulado, se añade la referencia legal y contractual aplicable y la decisión de alcance al registro del módulo. La acreditación contractual se incorpora al aprobar el servicio. [NIST CSF 2.0](https://csrc.nist.gov/pubs/cswp/29/the-nist-cybersecurity-framework-csf-20/final)
