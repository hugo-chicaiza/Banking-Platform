"""Documento vigente para los clientes de laboratorio que se presentan en ventanilla.

La semilla local crea fichas con la letra histórica 'P' (pasaporte) sin país emisor ni
vencimiento, y la proyección del laboratorio no trae los tipos CED/RUC/PAS del catálogo.
Clientes trata esa ficha como POR_COMPLETAR, así que Caja ya no la acepta como documento
vigente (decisión del 15/12/2026). Esta ayuda registra, solo en la base de prueba, el
pasaporte completo que tendría el cliente en Azure.
"""

from sqlalchemy import Connection, text

from app.modules.clientes.documentos_identidad import CODIGOS


def documento_vigente(conn: Connection, id_cliente: int) -> tuple[str, str]:
    """(tipo, número) que el cliente presenta; deja vigente su documento si hace falta."""
    letra, numero = conn.execute(
        text(
            "SELECT RTRIM(TipoDocumento), RTRIM(Identificacion)"
            " FROM Clientes.Cliente WHERE IdCliente=:id"
        ),
        {"id": id_cliente},
    ).one()
    tipo = CODIGOS.get(str(letra), str(letra))
    if tipo != "PAS":
        return tipo, str(numero)  # E7T u otro tipo sin vencimiento ni país
    conn.execute(
        text("""
        MERGE Catalogo.TipoDocumentoIdentidad AS t
        USING (SELECT 'PAS' AS Codigo) AS v ON t.Codigo = v.Codigo
        WHEN NOT MATCHED THEN INSERT
            (Codigo,Nombre,Algoritmo,PatronCaracteres,LongitudMinima,LongitudMaxima,
             AplicaNatural,AplicaJuridico,RequierePais,RequiereVencimiento,
             PermitePrincipal,AccionAlVencer)
        VALUES ('PAS',N'Pasaporte','NINGUNO','ALFANUMERICO',5,20,1,0,1,1,1,'Avisar');
        IF NOT EXISTS (SELECT 1 FROM Clientes.ClienteDocumento
                       WHERE IdCliente=:id AND TipoDocumento='PAS' AND Numero=:numero)
            INSERT Clientes.ClienteDocumento
                (IdCliente,TipoDocumento,Numero,Principal,Estado,CodigoPaisEmision,
                 FechaVencimiento)
            SELECT :id,'PAS',:numero,
                   CASE WHEN EXISTS (SELECT 1 FROM Clientes.ClienteDocumento
                                     WHERE IdCliente=:id AND Principal=1) THEN 0 ELSE 1 END,
                   'REGISTRADO','ECU','20991231';
        """),
        {"id": id_cliente, "numero": numero},
    )
    return tipo, numero
