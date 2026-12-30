# Radar de empleos

Busca dos veces por día ofertas **Backend Python** y **SOC / Ciberseguridad** (junior o semi senior, remotas o en Argentina) en Get on Board y Remotive, y avisa por Telegram solo las nuevas.

## Puesta en marcha

1. **Crear el bot:** en Telegram, hablale a `@BotFather` → `/newbot` → guardá el token.
2. **Obtener tu chat id:** mandale cualquier mensaje a tu bot y abrí
   `https://api.telegram.org/bot<TOKEN>/getUpdates` → copiá el número de `"chat":{"id": ...}`.
3. **Secretos en GitHub:** en el repo, Settings → Secrets and variables → Actions → New repository secret:
   - `TELEGRAM_TOKEN`
   - `TELEGRAM_CHAT_ID`
4. **Probar:** pestaña Actions → "Radar de empleos" → Run workflow. Tiene que llegarte "Radar de empleos activado".

## Ajustes

Todo está arriba de `radar.py`:
- `PERFILES`: consultas y palabras del título por perfil.
- `TITULO_EXCLUYE`: lo que se descarta (senior, lead, manager…).
- `MAX_POR_CORRIDA`, `DIAS_MAXIMOS`.

Para probar en tu compu sin mandar mensajes: `DRY_RUN=1 python radar.py`.
