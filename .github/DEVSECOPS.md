# Cómo subir el piso de requisitos

Cada módulo que desarrollas debe cerrar con pruebas que demuestren sus requisitos de seguridad.

## Qué revisa el pull request
- Los requisitos que ya tenían prueba la siguen teniendo: el número no puede bajar de `.github/devsecops_req_floor`.
- Lo que tu cambio agrega no trae hallazgos nuevos de semgrep, bandit ni secretos. Los hallazgos anteriores no bloquean.
- Sigue valiendo el CI de siempre: lint, tipos, pruebas, cobertura y dependencias.

## Pasos, en cada issue
1. **Elige los requisitos** que tu cambio implementa, de `.github/devsecops_requirements.txt`. Si no tienes el texto,
   pídelo al responsable de seguridad. ASVS es público (OWASP ASVS 5.0).
2. **Escribe o ubica la prueba.** Debe fallar si el requisito se rompe: compruébalo desactivando el control un momento.
3. **Etiquétala** con un comentario encima de la prueba: `# REQ asvs 7.4.1`
4. **Corre** `pytest <tu archivo de prueba>` y luego `python .github/devsecops_req_tests.py .`
5. **Sube el piso:** escribe en `.github/devsecops_req_floor` el número que muestra el script, en el mismo pull request.

## Reglas
- Si la prueba cubre solo una parte del requisito, **no lo etiquetes**: anota lo que falta en el issue.
- Si el código no cumple, se reporta como brecha. No se suben pruebas que fallen, se omitan o simulen el control.
- No bajes el piso, no borres identificadores de la lista ni desactives el check para poder fusionar.
- El repositorio es público: no copies texto de las normas PCI en comentarios, commits, issues ni pull requests;
  cita solo el identificador. Tampoco describas ahí fallos de seguridad sin corregir.

## En la revisión del pull request
El revisor confirma que cada etiqueta nueva corresponde a lo que la prueba realmente comprueba. El script solo cuenta
etiquetas; no puede saberlo.
