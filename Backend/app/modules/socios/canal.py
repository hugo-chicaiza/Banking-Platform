"""Canal de socios. Un proceso sirve a la entidad resuelta por el servidor."""

import hmac
import re
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import RLock

from sqlalchemy import Connection, Engine, RowMapping, Table, and_, func, select

from app.core.database.entidad import Entidad, en_entidad

from .credenciales import DIA, Politica, Secretos, codigo, coincide, derivar
from .tablas import acceso, anterior, equipo, evento, restriccion, reto

PUBLICAS = {"alta", "ingreso", "recuperar"}
CONTACTOS = {"celular": "Celular", "correo": "Correo"}
CAMBIO = {"alta", "clave", "recuperar"}
SALIDA = {"Sesion": None, "Actividad": None, "Dispositivo": None}
ERROR = "No se pudo validar la solicitud. Revisa los datos o inicia de nuevo."


@dataclass(frozen=True)
class Entrega:
    tipo: str
    destino: str = field(repr=False)
    contenido: str = field(repr=False)


@dataclass
class Resultado:
    mensaje: str = ERROR
    sesion: str | None = field(default=None, repr=False)

    @property
    def ok(self) -> bool:
        return self.mensaje == "Confirmado"


def por_socio(t: Table, a: RowMapping):
    return and_(t.c.IdEntidad == a["IdEntidad"], t.c.IdCliente == a["IdCliente"])


def ids(a: RowMapping):
    return {"IdEntidad": a["IdEntidad"], "IdCliente": a["IdCliente"]}


def actualizar(c: Connection, a: RowMapping, **valores):
    c.execute(acceso.update().where(por_socio(acceso, a)).values(**valores))


def limite(c: Connection, a: RowMapping, ahora: int) -> int | None:
    return c.scalar(
        select(func.max(restriccion.c.Hasta)).where(
            por_socio(restriccion, a),
            restriccion.c.Desde <= ahora,
            restriccion.c.Hasta > ahora,
        )
    )


def contacto_valido(accion: str, valor: str) -> bool:
    if accion == "celular":
        return bool(re.fullmatch(r"\+[1-9][0-9]{7,14}", valor))
    if accion == "correo":
        return (
            valor.isascii()
            and len(valor) <= 254
            and bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", valor))
        )
    return True


class Canal:
    def __init__(
        self,
        motor: Engine,
        entidad: Entidad,
        secretos: Secretos,
        politica: Politica,
        enviar: Callable[[Entrega], None],
        reloj: Callable[[], float] = time.time,
    ):
        if not entidad.activa or entidad.id <= 0:
            raise ValueError("Entidad inactiva")
        self.motor = motor
        self.entidad = entidad
        self.s = secretos
        self.p = politica
        self.enviar = enviar
        self.reloj = reloj
        self.relleno = derivar(secrets.token_urlsafe(32))
        self._turno = RLock()

    def mac(self, uso: str, valor: str) -> str:
        return self.s.mac(self.entidad.id, uso, valor)

    @contextmanager
    def transaccion(self) -> Iterator[tuple[Connection, list[Entrega]]]:
        # SQLite en memoria usa una sola conexión. En SQL Server también bloqueamos la fila.
        envios: list[Entrega] = []
        with self._turno, en_entidad(self.entidad), self.motor.begin() as c:
            yield c, envios
        for envio in envios:
            self.enviar(envio)

    def invitar(
        self, cliente: int, usuario: str, documento: str, celular: str, correo: str
    ) -> str:
        """Solo tras comprobar identidad y ambos destinos. No se publica como ruta."""
        if (
            not re.fullmatch("[a-zA-Z0-9]{4,64}", usuario)
            or usuario.lower() == documento.lower()
        ):
            raise ValueError("Identificador inválido")
        if not contacto_valido("celular", celular) or not contacto_valido(
            "correo", correo
        ):
            raise ValueError("Contactos inválidos")
        token = secrets.token_urlsafe(32)
        with self.transaccion() as (c, _):
            c.execute(
                acceso.insert().values(
                    IdEntidad=self.entidad.id,
                    IdCliente=cliente,
                    Alias=usuario.lower(),
                    DocumentoMac=self.mac("documento", documento),
                    Invitacion=self.mac("alta", token),
                    AltaHasta=int(self.reloj()) + DIA,
                    Celular=self.s.cifrar(celular),
                    Correo=self.s.cifrar(correo),
                )
            )
        return token

    def _buscar(self, c: Connection, filtro) -> RowMapping | None:
        return (
            c.execute(
                select(acceso)
                .where(acceso.c.IdEntidad == self.entidad.id, filtro)
                .with_hint(acceso, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
            )
            .mappings()
            .one_or_none()
        )

    def _evento(
        self,
        c: Connection,
        a: RowMapping,
        nombre: str,
        ahora: int,
        avisos: list[Entrega] | None = None,
    ):
        c.execute(evento.insert().values(**ids(a), Evento=nombre, Instante=ahora))
        if avisos is not None:
            for columna in CONTACTOS.values():
                avisos.append(
                    Entrega(
                        "aviso",
                        self.s.abrir(a[columna]),
                        f"{nombre}. Si no reconoces este evento, comunícate con el canal de fraude.",
                    )
                )

    def _vigente(self, a: RowMapping, sesion: str, huella: str, ahora: int) -> bool:
        return bool(
            sesion
            and a["Sesion"] == self.mac("sesion", sesion)
            and a["Dispositivo"] == huella
            and a["Bloqueo"] is None
            and ahora - a["Actividad"] < (300 if self.p.empresa else 120)
            and not self._renovar(a, ahora)
        )

    @staticmethod
    def _renovar(a: RowMapping, ahora: int) -> bool:
        return bool(
            a["Compromiso"]
            or (a["Cambio"] is not None and ahora >= a["Cambio"] + 365 * DIA)
        )

    def _fallo(self, c, a, ahora, envios, campo):
        n = a[campo] + 1
        actualizar(c, a, **{campo: n})
        self._evento(c, a, campo.upper(), ahora)
        if n >= 3:
            actualizar(c, a, Bloqueo=ahora, **SALIDA)
            c.execute(reto.delete().where(por_socio(reto, a)))
            self._evento(c, a, "BLOQUEO", ahora, envios)

    def iniciar(
        self,
        accion: str,
        navegador: str,
        sesion: str = "",
        usuario: str = "",
        clave: str = "",
        invitacion: str = "",
        valor: str = "",
    ) -> str:
        """También las solicitudes denegadas reciben una referencia opaca sin validez."""
        ref = secrets.token_urlsafe(32)
        huella = self.mac("equipo", navegador)
        publico = accion in PUBLICAS
        with self.transaccion() as (c, envios):
            ahora = int(self.reloj())
            a = self._buscar(
                c,
                acceso.c.Alias == usuario.lower()
                if publico
                else acceso.c.Sesion == self.mac("sesion", sesion),
            )
            usa_clave = accion not in {"recuperar", "alta"}
            valida = coincide(
                clave, (a["Clave"] if a and usa_clave else None) or self.relleno
            )
            if (
                not a
                or not navegador
                or (not publico and not self._vigente(a, sesion, huella, ahora))
            ):
                return ref
            if accion == "alta":
                if (
                    a["Clave"]
                    or ahora >= a["AltaHasta"]
                    or self.mac("alta", invitacion) != a["Invitacion"]
                ):
                    return ref
            elif not a["Clave"]:
                return ref
            if a["Bloqueo"] is not None and (
                accion not in {"recuperar", "alta"}
                or (a["FallosCodigo"] >= 3 and ahora < a["Bloqueo"] + 600)
            ):
                return ref
            if usa_clave and not valida:
                self._fallo(c, a, ahora, envios, "Fallos")
                return ref
            if a["UltimoEnvio"] is not None and ahora < a["UltimoEnvio"] + 10:
                return ref
            if accion in CONTACTOS and (
                limite(c, a, ahora)
                or not contacto_valido(accion, valor)
                or valor == self.s.abrir(a[CONTACTOS[accion]])
            ):
                return ref
            if accion == "revocar" and not re.fullmatch("[0-9a-f]{64}", valor):
                return ref
            conocido = c.scalar(
                select(equipo.c.Huella).where(
                    por_socio(equipo, a),
                    equipo.c.Huella == huella,
                    equipo.c.Revocado.is_(None),
                )
            )
            otro = None
            if accion == "recuperar":
                otro = Entrega("recuperación", self.s.abrir(a["Correo"]), codigo())
            elif accion in CONTACTOS:
                otro = Entrega("contacto", valor, codigo())
            elif accion == "ingreso" and not conocido:
                otro = Entrega("aprobación de equipo", str(a["IdCliente"]), codigo())
            otp = codigo()
            vence = ahora + self.p.vigencia
            ref_mac = self.mac("reto", ref)
            c.execute(reto.delete().where(por_socio(reto, a)))
            c.execute(
                reto.insert().values(
                    **ids(a),
                    Referencia=ref_mac,
                    Accion=accion,
                    CodigoMac=self.mac(ref_mac, otp),
                    ExtraMac=self.mac("extra" + ref_mac, otro.contenido)
                    if otro
                    else None,
                    Vence=vence,
                    ExtraVence=ahora + DIA if accion == "recuperar" else vence,
                    Datos=self.s.cifrar(
                        valor if accion in CONTACTOS or accion == "revocar" else ""
                    ),
                    Vinculo=None if publico else a["Sesion"],
                    Equipo=huella,
                )
            )
            actualizar(c, a, UltimoEnvio=ahora)
            self._evento(
                c,
                a,
                "RETO_" + accion.upper(),
                ahora,
                envios if accion == "recuperar" else None,
            )
            envios.append(Entrega("generador", str(a["IdCliente"]), otp))
            if otro:
                envios.append(otro)
        return ref

    def confirmar(
        self,
        referencia: str,
        navegador: str,
        codigo: str,
        extra: str = "",
        nueva: str = "",
        sesion: str = "",
    ) -> Resultado:
        huella = self.mac("equipo", navegador)
        ref = self.mac("reto", referencia)
        with self.transaccion() as (c, envios):
            ahora = int(self.reloj())
            filtro = and_(reto.c.IdEntidad == self.entidad.id, reto.c.Referencia == ref)
            cliente = c.scalar(select(reto.c.IdCliente).where(filtro))
            if cliente is None:
                return Resultado()
            a = self._buscar(c, acceso.c.IdCliente == cliente)
            r = c.execute(select(reto).where(filtro)).mappings().one_or_none()
            if not a or not r or r["Equipo"] != huella:
                return Resultado()
            accion = r["Accion"]
            if r["Vinculo"] and (
                r["Vinculo"] != a["Sesion"]
                or not self._vigente(a, sesion, huella, ahora)
            ):
                return Resultado()
            if ahora >= r["Vence"] or (accion == "alta" and ahora >= a["AltaHasta"]):
                c.execute(reto.delete().where(filtro))
                self._evento(c, a, "RETO_VENCIDO", ahora)
                return Resultado()
            correcto = hmac.compare_digest(r["CodigoMac"], self.mac(ref, codigo))
            if r["ExtraMac"]:
                correcto &= ahora < r["ExtraVence"] and hmac.compare_digest(
                    r["ExtraMac"], self.mac("extra" + ref, extra)
                )
            if not correcto:
                self._fallo(c, a, ahora, envios, "FallosCodigo")
                return Resultado()
            c.execute(reto.delete().where(filtro))
            valor = self.s.abrir(r["Datos"])
            if accion in CAMBIO:
                error = self._cambiar(c, a, nueva, ahora)
                if error:
                    return Resultado(error + " Vuelve a solicitar los códigos.")
            elif accion == "ingreso":
                if self._renovar(a, ahora):
                    return Resultado(
                        "Renueva tu clave mediante recuperación para continuar."
                    )
                return self._ingresar(c, a, huella, ahora, envios)
            elif accion in CONTACTOS and not limite(c, a, ahora):
                c.execute(
                    restriccion.insert().values(
                        **ids(a), Motivo=accion, Desde=ahora, Hasta=ahora + DIA
                    )
                )
                actualizar(c, a, **{CONTACTOS[accion]: self.s.cifrar(valor)}, **SALIDA)
            elif accion == "revocar":
                cambio = c.execute(
                    equipo.update()
                    .where(
                        por_socio(equipo, a),
                        equipo.c.Huella == valor,
                        equipo.c.Revocado.is_(None),
                    )
                    .values(Revocado=ahora, Cambio=ahora)
                )
                if cambio.rowcount != 1:
                    return Resultado()
                actualizar(c, a, **SALIDA)
            else:
                return Resultado()
            actualizar(c, a, Fallos=0, FallosCodigo=0, Bloqueo=None, UltimoEnvio=None)
            self._evento(c, a, accion.upper(), ahora, envios)
            return Resultado("Confirmado")

    def _cambiar(self, c, a, nueva, ahora):
        error = self.p.evaluar(nueva, a["Alias"])
        if error:
            return error
        if a["Clave"]:
            historial = c.scalars(
                select(anterior.c.Clave)
                .where(por_socio(anterior, a))
                .order_by(anterior.c.Id.desc())
                .limit(5)
            )
            if coincide(nueva, a["Clave"]) or any(
                coincide(nueva, v) for v in historial
            ):
                return "Elige una clave distinta de las anteriores."
            c.execute(
                anterior.insert().values(**ids(a), Clave=a["Clave"], Cambio=a["Cambio"])
            )
        actualizar(
            c,
            a,
            Clave=derivar(nueva),
            Cambio=ahora,
            Invitacion=None,
            Compromiso=False,
            **SALIDA,
        )
        return None

    def _ingresar(self, c, a, huella, ahora, envios):
        previo = (
            c.execute(
                select(equipo).where(por_socio(equipo, a), equipo.c.Huella == huella)
            )
            .mappings()
            .first()
        )
        if previo and previo["Revocado"] is not None:
            return Resultado(
                "Equipo revocado. Usa otro navegador para registrarte de nuevo."
            )
        if not previo:
            c.execute(
                equipo.insert().values(
                    **ids(a),
                    Huella=huella,
                    Alta=ahora,
                    Cambio=ahora,
                    UltimoUso=ahora,
                    Origen="navegador-qa",
                )
            )
            self._evento(c, a, "NUEVO_EQUIPO", ahora, envios)
        else:
            c.execute(
                equipo.update()
                .where(por_socio(equipo, a), equipo.c.Huella == huella)
                .values(UltimoUso=ahora)
            )
        if a["Sesion"] and ahora - a["Actividad"] < (300 if self.p.empresa else 120):
            self._evento(c, a, "SESION_REEMPLAZADA", ahora, envios)
        token = secrets.token_urlsafe(32)
        actualizar(
            c,
            a,
            Sesion=self.mac("sesion", token),
            Actividad=ahora,
            Dispositivo=huella,
            Fallos=0,
            FallosCodigo=0,
            UltimoEnvio=None,
        )
        self._evento(c, a, "INGRESO", ahora)
        return Resultado("Confirmado", token)

    def estado(self, sesion: str, navegador: str, salir: bool = False) -> dict | None:
        with self.transaccion() as (c, _):
            ahora = int(self.reloj())
            a = self._buscar(c, acceso.c.Sesion == self.mac("sesion", sesion))
            huella = self.mac("equipo", navegador)
            if not a or huella != a["Dispositivo"]:
                return None
            if salir or not self._vigente(a, sesion, huella, ahora):
                actualizar(c, a, **SALIDA)
                self._evento(c, a, "SALIDA" if salir else "CADUCIDAD", ahora)
                return None
            actualizar(c, a, Actividad=ahora)
            lista = c.execute(
                select(equipo)
                .where(por_socio(equipo, a), equipo.c.Revocado.is_(None))
                .order_by(equipo.c.UltimoUso.desc())
            ).mappings()
            return {
                "usuario": a["Alias"],
                "restriccion": limite(c, a, ahora),
                "inactividad": 300 if self.p.empresa else 120,
                "equipos": [
                    {
                        "id": d["Huella"],
                        "actual": d["Huella"] == huella,
                        "alta": d["Alta"],
                        "uso": d["UltimoUso"],
                    }
                    for d in lista
                ],
            }
