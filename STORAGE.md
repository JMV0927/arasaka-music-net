# Almacenamiento persistente

Render Free elimina los archivos locales al reiniciar o desplegar. La aplicación conserva SQLite para desarrollo local y usa PostgreSQL cuando existe `DATABASE_URL`.

## Configurar Neon Free

1. Crea un proyecto PostgreSQL en [Neon](https://console.neon.tech/). Su plan Free ofrece almacenamiento persistente de hasta 1 GB; el cómputo puede suspenderse tras 5 minutos sin actividad.
2. En **Connect**, copia la cadena de conexión agrupada (*pooled*) para el proyecto. Debe usar SSL (`sslmode=require`).
3. En el servicio de Render, agrega `DATABASE_URL` con esa cadena y `DATABASE_URL_REQUIRED=true`. No incluyas la cadena en Git ni la compartas por el chat.
4. Antes de desplegar código que use PostgreSQL, migra la copia SQLite local:

   ```powershell
   python migrate_sqlite_to_postgres.py --source .\arasaka_music.db
   ```

   El script pide la cadena de Neon sin mostrarla, valida el archivo y mezcla las filas por ID. Si encuentra IDs con contenido diferente, aborta sin escribir; no elimina el archivo de origen.
5. Despliega la aplicación y comprueba que las canciones y publicaciones aparecen. Conserva `arasaka_music.db` como respaldo local.

La app rechaza iniciar en Render si `DATABASE_URL_REQUIRED=true` pero no hay una `DATABASE_URL`, para evitar volver silenciosamente a SQLite efímero.

## Almacenar carátulas y audios

Render Free no conserva archivos guardados en el disco local. Las carátulas y los audios se guardan en Cloudinary, mientras que PostgreSQL conserva sus enlaces e identificadores; no se configura una fecha de expiración para los archivos. El plan de Cloudinary tiene cuotas de almacenamiento y transferencia, así que revisa su uso si crece la biblioteca.

1. Crea una cuenta en [Cloudinary](https://cloudinary.com/users/register_free) y consulta **Cloud name**, **API Key** y **API Secret** en la configuración de API Keys.
2. En Render, agrega `CLOUDINARY_URL` como variable privada del servicio. Usa el formato `cloudinary://API_KEY:API_SECRET@CLOUD_NAME`; no la pongas en Git ni la compartas por el chat. Para probar subidas localmente, agrégala a tu `.env` privado.
3. Despliega la aplicación. Al arrancar, agrega las nuevas columnas a `songs` sin borrar las canciones existentes.
4. El formulario acepta carátulas JPG, PNG y WebP de hasta 5 MB y audios MP3, M4A, OGG y WAV de hasta 20 MB. Ambos archivos son opcionales para conservar el comportamiento actual.

Si no está configurado `CLOUDINARY_URL`, el sitio sigue funcionando para canciones sin archivos y muestra un error claro cuando alguien intenta subir medios.

Documentación del proveedor: [planes de Neon](https://neon.com/docs/introduction/plans) y [conexión desde una aplicación](https://neon.com/docs/connect/connect-from-any-app).
