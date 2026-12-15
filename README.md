# Web institucional de Punto Tec

Archivos estáticos (HTML, CSS y JS sin compilar). No depende del CRM: se publica aparte.

- `index.html`: la web pública (servicios, bot, calculadora, rubros, contacto).
- `acceso.html`: acceso de clientes. Cuando se completa `PORTAL_URL`, lleva directo al login único.
- `portal/`: el portal con login único (servidor FastAPI aparte, ver `portal/README.md`).
- `img/icono.svg`: logo Punto Tec (círculo con muesca). `icono-180.png` e `icono-512.png` para celulares y redes.
- El formulario de contacto no necesita servidor: arma el mensaje y abre WhatsApp al 353 732-5637.

## Publicarla en Render (gratis)

1. Render → **New → Static Site** → elegí este repo.
2. **Name**: `puntotec` · **Branch**: `main` · **Root Directory**: vacío
   · **Build Command**: vacío · **Publish Directory**: `.`
3. **Deploy Static Site**. Queda en `https://puntotec.onrender.com` (o parecido). Los sitios
   estáticos de Render no se duermen.

Cada cambio en este repo que llegue a `main` se publica solo.

## Sumar el dominio puntotec.com.ar (cuando lo tengas)

1. Render → el sitio → **Settings → Custom Domains → Add**: `puntotec.com.ar` y `www.puntotec.com.ar`.
2. Render muestra qué registros DNS cargar. En Cloudflare (o donde manejes el DNS): un
   `CNAME` de `www` a `puntotec.onrender.com` y, para el dominio pelado, el `CNAME`/`ALIAS`
   (en Cloudflare se puede usar CNAME en la raíz) que indique Render.
3. Render pone el certificado HTTPS solo, en unos minutos.

## Cambiar datos de contacto

WhatsApp, mail, Instagram y ciudad están en `index.html` (buscá `wa.me`, `mailto:` e `instagram`)
y en `acceso.html`. El número para el formulario está en la variable `WHATSAPP` al final de `index.html`.
