"""Підготовка зображення до надсилання моделі.

Файл, який надіслав користувач, — недовірені байти: це може бути не
зображення, зображення завбільшки 40 мегапікселів, фото, повернуте на
бік (орієнтація записана в EXIF, а не в пікселях), або знімок 300 × 200,
на якому цифр не розібрати. Модуль вирішує, що з цього можна віддати
моделі і в якому вигляді. Про модель він не знає: повертає підготовлені
байти й відомості про них, а як вкласти їх у запит — справа `app/llm.py`.

Функція `prepare` — заготовка. Рішення з розділу 2 практичної роботи:

* що вважати неприйнятним файлом і яку помилку повернути: не
  зображення, порожній файл, завеликий файл, завеликий у пікселях;
* чи враховувати орієнтацію з EXIF (фото з телефона);
* до якого розміру зменшувати і чи зменшувати взагалі — ціна зображення
  в токенах росте з роздільністю, а дрібний шрифт зі зменшенням
  зливається;
* у якому форматі надсилати: PNG без втрат чи JPEG, який менший;
* чи відсіювати завідомо непридатні знімки ще до моделі (надто малі,
  надто розмиті) — і що тоді сказати користувачеві.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

UPLOAD_MAX_BYTES = int(float(os.getenv("UPLOAD_MAX_MB", "10")) * 1024 * 1024)
IMAGE_MAX_SIDE = int(os.getenv("IMAGE_MAX_SIDE", "1600"))


class ImageError(Exception):
    """Файл не можна віддати моделі. Повідомлення — для користувача."""


@dataclass
class PreparedImage:
    """Зображення, готове до надсилання.

    `data` і `mime` — те, що піде моделі. `original` і `sent` — розміри
    до й після підготовки, наприклад `{"width": 1240, "height": 1754,
    "bytes": 179639}`: сторінка показує їх поруч із токенами, щоб було
    видно, скільки коштує роздільність.
    """

    data: bytes
    mime: str
    original: dict
    sent: dict



from PIL import Image, ImageOps, UnidentifiedImageError
from io import BytesIO

def prepare(content: bytes) -> PreparedImage:
    if not content: raise ImageError('Порожній файл')
    if len(content)>UPLOAD_MAX_BYTES: raise ImageError('Файл завеликий')
    try:
        with Image.open(BytesIO(content)) as im:
            if im.width*im.height>40_000_000: raise ImageError('Забагато пікселів')
            im.verify()
        with Image.open(BytesIO(content)) as im:
            original=dict(width=im.width,height=im.height,bytes=len(content))
            im=ImageOps.exif_transpose(im).convert('RGB')
            if min(im.size)<100: raise ImageError('Зображення замале, перезніміть документ')
            im.thumbnail((IMAGE_MAX_SIDE,IMAGE_MAX_SIDE),Image.Resampling.LANCZOS)
            out=BytesIO(); im.save(out,format='PNG'); data=out.getvalue()
            return PreparedImage(data,'image/png',original,dict(width=im.width,height=im.height,bytes=len(data)))
    except (OSError,ValueError,Image.DecompressionBombError) as e:
        raise ImageError('Некоректне або пошкоджене зображення') from e
