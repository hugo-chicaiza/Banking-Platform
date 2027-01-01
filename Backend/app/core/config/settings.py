import re
from datetime import date
from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Única excepción a HTTPS: el FE y el callback locales (Vite) en la máquina del dev
_HOSTS_LOCALES = {"localhost", "127.0.0.1", "::1"}


def _exigir_https(nombre: str, valor: str) -> None:
    partes = urlsplit(valor)
    if partes.scheme == "https" or (
        partes.scheme == "http" and partes.hostname in _HOSTS_LOCALES
    ):
        return
    raise ValueError(f"{nombre} debe usar https:// (http:// solo para localhost)")


# Prefijo de las API keys del entorno Staging de WorkOS (las de producción: sk_live_)
_PREFIJO_CLAVE_STAGING = "sk_test_"


def _validar_regex_origen(regex: str, frontend_url: str | None, clave: str) -> None:
    """FRONTEND_ORIGIN_REGEX solo en backend-dev: WorkOS Staging y hosts hermanos de
    FRONTEND_URL (misma cuenta de Cloudflare). Si no se cumple, falla el arranque.
    """
    if not clave.startswith(_PREFIJO_CLAVE_STAGING):
        raise ValueError(
            "FRONTEND_ORIGIN_REGEX solo se permite con la API key de WorkOS Staging "
            f"({_PREFIJO_CLAVE_STAGING}...)"
        )
    if not regex.startswith("^https://") or not regex.endswith("$"):
        raise ValueError(
            "FRONTEND_ORIGIN_REGEX debe empezar con ^https:// y terminar en $"
        )
    try:
        patron = re.compile(regex)
    except re.error as exc:
        raise ValueError(
            f"FRONTEND_ORIGIN_REGEX no es una regex válida: {exc}"
        ) from None
    host = urlsplit(frontend_url or "").hostname or ""
    dominio = host.partition(".")[2]
    if "." not in dominio:
        raise ValueError(
            "FRONTEND_ORIGIN_REGEX requiere un FRONTEND_URL con dominio propio "
            "(p. ej. https://app.cuenta.workers.dev)"
        )
    # Debe terminar en el dominio de FRONTEND_URL escapado: \.cuenta\.workers\.dev$
    sufijos = (
        "\\." + dominio.replace(".", "\\.") + "$",
        re.escape("." + dominio) + "$",
    )
    if not regex.endswith(sufijos):
        raise ValueError(
            f"FRONTEND_ORIGIN_REGEX debe terminar en {sufijos[0]} (dominio de "
            "FRONTEND_URL)"
        )
    # Errores típicos (alternativas sin agrupar, comodines): no deben aceptar otro sitio.
    # Sin control de http: el chequeo de ^https:// de arriba ya lo descarta
    controles = (
        "https://evil.com",
        f"https://{host}.evil.com",
        f"https://x.{dominio}.evil.com",
    )
    if any(patron.fullmatch(control) for control in controles):
        raise ValueError("FRONTEND_ORIGIN_REGEX acepta hosts fuera de FRONTEND_URL")


class Settings(BaseSettings):
    e111_grupos_workos: dict[str, Annotated[int, Field(gt=0, le=2147483647)]] = {}

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "staging", "production"] = "production"
    app_name: str = "banking-platform-backend"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # E0-13: "texto" (una línea con trace=) o "json" (una línea JSON por registro)
    log_formato: Literal["texto", "json"] = "texto"
    # E0-05: minutos que un evento puede esperar en la bandeja de salida antes de que se
    # alerte (registro AUD_RELEVO_ALERTA y evento en la bitácora)
    aud_relevo_alerta_minutos: int = 10
    # Puerto no estándar; local solo en loopback. En Azure: APP_HOST=0.0.0.0 y WEBSITES_PORT=APP_PORT
    app_host: str = "127.0.0.1"
    app_port: int = 8471
    # Por minuto y por IP. Mientras no se configure el proxy en Azure, todos llegan con
    # la misma IP y comparten el límite.
    limite_peticiones_activo: bool = True
    editor_accesos_activo: bool = False
    editor_funciones_activo: bool = False
    # SEG-I03: valida incompatibilidades por entidad una vez aplicada su migración.
    segregacion_funciones_activa: bool = False
    # Activar una segunda cooperativa. Solo development: con bases locales
    # `*_desechable`; en Azure sigue bloqueada aunque se encienda.
    activacion_entidades_habilitada: bool = False
    # Opt-in (apagado): servidores remotos de DESARROLLO, separados por coma, donde
    # también se puede activar. Exige el ajuste anterior y que ambas bases estén aquí.
    activacion_entidades_servidores_dev: str = ""

    # E5-05: código MFA (WorkOS TOTP) antes de mostrar datos completos del cliente.
    # Encendido por defecto; apagarlo (false) deja la revelación solo con permiso y auditoría.
    revelacion_exige_mfa: bool = True
    exportacion_pausa_segundos: int = Field(default=1, ge=1, le=60)
    exportacion_umbral: int = Field(default=1000, ge=1, le=1000000)
    exportacion_ventana_minutos: int = Field(default=1440, ge=1, le=10080)

    @property
    def e104_politica_roles_activa(self) -> bool:
        from app.modules.auth.politica_roles import institucional

        return institucional().activa

    @property
    def e104_politica_roles(self) -> str | None:
        from app.modules.auth.politica_roles import institucional

        politica = institucional().politica
        return politica.model_dump_json() if politica else None

    @property
    def e104_permiso_aprobar_roles(self) -> str:
        from app.modules.auth.politica_roles import institucional

        return institucional().permiso

    @property
    def e104_recuperar_correo(self) -> bool:
        from app.modules.auth.politica_roles import institucional

        return institucional().recuperar_correo

    e907_instrumentos_demo: bool = False
    # Buró ficticio para desarrollo con bases SQL locales y datos sintéticos.
    cre_buro_simulado_habilitado: bool = False
    e913_devengo_cierre: bool = False
    e613_inicio_devengo: date | None = None
    e914_cierre_mensual: bool = False

    limite_lectura_por_minuto: int = 300
    limite_escritura_por_minuto: int = 60
    limite_sensible_por_minuto: int = 5

    db_driver: str = "ODBC Driver 18 for SQL Server"
    db_port: int = 1433
    db_encrypt: str = "yes"
    db_trust_server_certificate: str = "no"
    db_connection_timeout: int = 30
    db_auth_mode: Literal["sql", "managed_identity"] = "sql"
    azure_client_id: str = ""

    cooperativa_db_server: str = ""
    cooperativa_db_name: str = "CooperativaDB"
    cooperativa_db_user: str = ""
    cooperativa_db_password: SecretStr = SecretStr("")
    e201_servicio_sql_user: str = ""
    e201_servicio_sql_password: SecretStr = SecretStr("")

    seguridad_db_server: str = ""
    seguridad_db_name: str = "SeguridadDB"
    seguridad_db_user: str = ""
    seguridad_db_password: SecretStr = SecretStr("")

    def _bases_locales(self) -> bool:
        locales = _HOSTS_LOCALES | {r"(localdb)\mssqllocaldb", "[::1]"}
        return (
            self.cooperativa_db_server.strip().lower() in locales
            and self.seguridad_db_server.strip().lower() in locales
        )

    @property
    def permite_buro_simulado(self) -> bool:
        """Habilita el buró ficticio únicamente en laboratorios locales."""
        return (
            self.cre_buro_simulado_habilitado
            and self.app_env == "development"
            and self._bases_locales()
        )

    @property
    def activacion_en_servidor_dev(self) -> bool:
        """Desarrollo compartido: los dos servidores están nombrados uno por uno."""
        permitidos = {
            s.strip().lower()
            for s in self.activacion_entidades_servidores_dev.split(",")
            if s.strip()
        }
        return (
            self.activacion_entidades_habilitada
            and self.app_env == "development"
            and self.cooperativa_db_server.strip().lower() in permitidos
            and self.seguridad_db_server.strip().lower() in permitidos
        )

    @property
    def permite_activar_entidades(self) -> bool:
        """La marca de base desechable se comprueba además al activar."""
        return self.activacion_en_servidor_dev or (
            self.activacion_entidades_habilitada
            and self.app_env == "development"
            and self._bases_locales()
            and self.cooperativa_db_name.endswith("_desechable")
            and self.seguridad_db_name.endswith("_desechable")
        )

    # E0-01: ejecutor de migraciones. Apagado hasta que el responsable lo active. Usa el
    # login ADMINISTRATIVO (cadena ODBC completa, secreto aparte), nunca el de la app.
    migraciones_habilitadas: bool = False
    migraciones_odbc_cooperativa: SecretStr = SecretStr("")
    migraciones_odbc_seguridad: SecretStr = SecretStr("")

    atm_hsm_aes_key_hex: str = ""
    atm_hsm_pin_generation_key_hex: str = ""
    atm_hsm_key_reference: str = "TEST-KEY-01"

    # JWT ATM: clave RSA exclusiva, inyectada por configuración segura. Sin valores
    # predeterminados de despliegue: si falta la clave, iss o aud, no se emite sesión.
    atm_jwt_private_key_pem: SecretStr = SecretStr("")
    atm_jwt_issuer: str = ""
    atm_jwt_audience: str = ""

    # Archivo externo con hashes/metadatos; se relee en cada autenticación para
    # aplicar revocaciones sin depender de la caché de Settings o del proceso.
    atm_terminal_credentials_file: str = ""

    # Ejecutor independiente: no se inicia desde FastAPI. Intentos POR ejecucion,
    # nunca un contador acumulado ni los intentos fallidos del PIN del cliente.
    atm_pin_recovery_enabled: bool = False
    atm_pin_recovery_min_age_seconds: int = Field(default=30, ge=0, le=86400)
    atm_pin_recovery_max_age_seconds: int = Field(default=1800, ge=1, le=604800)
    atm_pin_recovery_batch_size: int = Field(default=20, ge=1, le=200)
    atm_pin_recovery_budget_seconds: int = Field(default=45, ge=1, le=300)
    atm_pin_recovery_max_attempts_per_run: int = Field(default=3, ge=1, le=10)
    atm_pin_recovery_retry_delay_seconds: float = Field(default=1, ge=0, le=30)

    # WorkOS AuthKit (F-03), patrón BFF: el navegador solo recibe una cookie cifrada
    workos_api_key: SecretStr = SecretStr("")
    workos_client_id: str = ""
    workos_eventos_personal: bool = False
    workos_issuer: str = ""
    personal_mfa_obligatorio: bool = False
    personal_roles_excepcion_authkit: str = ""
    # Clave Fernet con la que se cifra la cookie de sesión
    workos_cookie_password: SecretStr = SecretStr("")
    # URL de GET /api/v1/auth/callback tal como la ve el navegador
    workos_redirect_uri: str = ""
    # Origen del FE (esquema://host[:puerto], sin ruta): redirecciones y control CSRF
    frontend_url: str = ""
    # Organización de WorkOS de la cooperativa (EnquoCoop): todos los usuarios internos
    # son miembros de ella y su rol vive en esa membresía (C-05)
    workos_organization_id: str = ""
    # Solo backend-dev, nunca producción: orígenes extra del FE (previews de PR de
    # Cloudflare), aceptados si llegan en X-Forwarded-Host desde el Worker. Ejemplo:
    # ^https://[a-z0-9-]+-banking-platform-front\.cuenta\.workers\.dev$
    frontend_origin_regex: str = ""
    # ASVS 4.1.3 / 15.3.4: secreto compartido con el Worker de Cloudflare. Solo una
    # petición que lo trae (X-Proxy-Secreto) puede fijar la IP del usuario (X-Cliente-Ip).
    # Vacío (local) = se usa la IP de la conexión. Mismo valor que el secreto del Worker
    proxy_secreto: SecretStr = SecretStr("")
    # True = se rechaza (403) toda petición que no venga del Worker con el secreto
    proxy_exigido: bool = False

    # SEG-I07.1: origen de las claves de documentos y sobres de PIN. `configuracion` usa
    # DOCUMENTOS_CLAVE y SOBRE_PIN_CLAVE; `keyvault` lee sus versiones del gestor.
    gestor_claves: Literal["configuracion", "keyvault"] = "configuracion"
    # https://<nombre>.vault.azure.net
    key_vault_url: str = ""
    # Los pone App Service al activar la identidad administrada; no se configuran a mano
    identity_endpoint: str = ""
    identity_header: SecretStr = SecretStr("")

    # Adaptador simulado solo para development con bases locales (o servidores de desarrollo
    # listados en hsm_sim_servidores_dev_permitidos) y datos sintéticos.
    # No configurar en staging/Azure/producción; no sustituye un HSM o almacén gestionado.
    hsm_sim_clave_pan: SecretStr = SecretStr("")  # AES-256: 64 hex
    # Rotación simulada: número de versión de HSM_SIM_CLAVE_PAN
    hsm_sim_version_pan: int = Field(default=1, ge=1, le=32767)
    # Versión -> clave AES-256 (64 hex) retirada del cifrado pero aún legible, en JSON
    hsm_sim_claves_pan_anteriores: dict[int, SecretStr] = {}
    hsm_sim_clave_hmac_pan: SecretStr = SecretStr(
        ""
    )  # HMAC-SHA-256: clave independiente de 64 hex
    hsm_sim_clave_pvk: SecretStr = SecretStr("")  # 3DES IBM 3624: 32 o 48 hex
    # keyReference -> clave AES-256 del PIN Block ISO-4 (64 hex), en JSON
    hsm_sim_claves_pin_block: dict[str, SecretStr] = {}
    # La que usa el endpoint de pruebas que simula el PIN pad
    hsm_sim_referencia_pin_block: str = "TEST-KEY-01"
    # Opt-in (apagado): servidores remotos de DESARROLLO, separados por coma, donde se
    # tolera el simulador. Solo cuenta con app_env=development y si ambas bases coinciden.
    hsm_sim_servidores_dev_permitidos: str = ""

    # Sobre de PIN de débito (TAR-07): PDF con el PIN temporal, cifrado en reposo y
    # entregado una sola vez. Sin clave no se generan sobres.
    sobre_pin_clave: SecretStr = SecretStr("")  # AES-256-GCM: 64 hex
    sobre_pin_dias: Annotated[int, Field(ge=1, le=365)] = 30
    # Carpeta local mientras no hay MongoDB (solo fuera de producción)
    sobre_pin_dir: str = ".sobres_pin"
    # Presentación previa al alta de Entidad; vacías = instalación sin configurar.
    cooperativa_nombre: str = ""
    cooperativa_sitio_web: str = ""

    # MongoDB (Azure Cosmos DB for MongoDB o Atlas). Vacío = sin MongoDB
    mongo_uri: SecretStr = SecretStr("")
    mongo_db: str = "banking_platform"

    # Documentos (E5-08, P4-10): contenido cifrado (AES-256-GCM) en la colección
    # `documentos` de MongoDB; sin clave o sin MONGO_URI responde 503.
    documentos_clave: SecretStr = SecretStr("")  # AES-256-GCM: 64 hex
    creditos_omitir_mongo_plan_pdf: bool = Field(
        default=False,
        description=(
            "Omite MongoDB para todos los archivos: el PDF del plan de crédito se genera al "
            "descargar; las subidas (clientes, firmas) y los instrumentos demo responden 503 "
            "ALMACEN_DOCUMENTAL_OMITIDO y la tarea de archivos huérfanos no hace nada"
        ),
    )
    documentos_clamav_host: str = ""
    documentos_clamav_port: Annotated[int, Field(ge=1, le=65535)] = 3310
    documentos_max_bytes: Annotated[int, Field(ge=1024, le=15 * 1024 * 1024)] = (
        5 * 1024 * 1024
    )
    # Reputación opcional por hash (core/documentos/analisis.py). Vacía = solo reglas
    # locales. Solo se envía el SHA-256, nunca el archivo (LOPDP).
    virustotal_api_key: SecretStr = SecretStr("")

    # Vínculos administrados por despliegue, nunca por el navegador ni por email.
    workos_audit_user_ids: dict[
        str, Annotated[int, Field(strict=True, ge=1, le=2147483647)]
    ] = Field(default_factory=dict)

    # De campo, como _regex_origen: el error no vuelca el resto de la configuración
    @field_validator("activacion_entidades_habilitada")
    @classmethod
    def _activacion_solo_desarrollo(cls, valor: bool, info: ValidationInfo) -> bool:
        if valor and info.data.get("app_env") != "development":
            raise ValueError(
                "ACTIVACION_ENTIDADES_HABILITADA solo se permite en development"
            )
        return valor

    @field_validator("workos_audit_user_ids")
    @classmethod
    def _vinculos_auditoria(cls, valor: dict[str, int]) -> dict[str, int]:
        if any(not clave.startswith("user_") or len(clave) <= 5 for clave in valor):
            raise ValueError("Cada vínculo debe identificar un usuario WorkOS user_…")
        if len(set(valor.values())) != len(valor):
            raise ValueError(
                "Cada usuario de auditoría debe tener un único vínculo WorkOS"
            )
        return valor

    @field_validator("frontend_url")
    @classmethod
    def _solo_origen(cls, valor: str) -> str:
        valor = valor.rstrip("/")
        partes = urlsplit(valor)
        if valor and (
            partes.scheme not in ("http", "https")
            or not partes.netloc
            or partes.path
            or partes.query
        ):
            raise ValueError("FRONTEND_URL debe ser solo esquema://host[:puerto]")
        if valor:
            _exigir_https("FRONTEND_URL", valor)
        return valor

    @field_validator("workos_redirect_uri")
    @classmethod
    def _callback_https(cls, valor: str) -> str:
        if valor:
            if not urlsplit(valor).netloc:
                raise ValueError("WORKOS_REDIRECT_URI debe ser una URL completa")
            _exigir_https("WORKOS_REDIRECT_URI", valor)
        return valor

    # De campo y no de modelo: el error de Pydantic muestra solo este valor y no vuelca
    # al log de arranque el resto de la configuración (claves y contraseñas).
    # Va después de workos_api_key y frontend_url, que ya están en info.data.
    @field_validator("frontend_origin_regex")
    @classmethod
    def _regex_origen(cls, valor: str, info: ValidationInfo) -> str:
        if valor:
            clave = info.data.get("workos_api_key") or SecretStr("")
            _validar_regex_origen(
                valor, info.data.get("frontend_url"), clave.get_secret_value()
            )
        return valor

    def odbc_connection_string(self, db: Literal["cooperativa", "seguridad"]) -> str:
        server = getattr(self, f"{db}_db_server")
        parts = [
            f"DRIVER={{{self.db_driver}}}",
            f"SERVER=tcp:{server},{self.db_port}",
            f"DATABASE={getattr(self, f'{db}_db_name')}",
            f"Encrypt={self.db_encrypt}",
            f"TrustServerCertificate={self.db_trust_server_certificate}",
            f"Connection Timeout={self.db_connection_timeout}",
        ]
        if self.db_auth_mode == "managed_identity":
            parts.append("Authentication=ActiveDirectoryMsi")
            if self.azure_client_id:
                parts.append(f"UID={self.azure_client_id}")
        else:
            password = getattr(self, f"{db}_db_password").get_secret_value()
            parts += [f"UID={getattr(self, f'{db}_db_user')}", f"PWD={password}"]
        return ";".join(parts)


@lru_cache
def get_settings() -> Settings:
    return Settings()
