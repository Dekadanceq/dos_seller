from __future__ import annotations

from typing import Any


def get_publication_requirements() -> dict[str, Any]:
    return {
        "requirements": [
            {
                "title": "Предмет и шаблон",
                "detail": (
                    "Для публикации карточка должна создаваться по конкретному subjectID, "
                    "а характеристики нужно сверять с seller template этого предмета."
                ),
                "source": "WB Product Management API",
            },
            {
                "title": "Габариты и вес",
                "detail": (
                    "Для карточки нужны dimensions: length, width, height в сантиметрах и "
                    "weightBrutto в килограммах."
                ),
                "source": "WB Product Management API",
            },
            {
                "title": "Размеры и barcodes",
                "detail": (
                    "Даже для безразмерного товара в блоке sizes нужен barcode/skus. "
                    "WB позволяет генерировать barcodes через /content/v2/barcodes."
                ),
                "source": "WB Product Management API",
            },
            {
                "title": "Название и описание",
                "detail": (
                    "Название карточки должно быть коротким; в schema WB поле title ограничено 60 символами. "
                    "Описание передается в самой карточке, но его стоит держать фактическим и без мусора источника. "
                    "По правилам WB лимит описания зависит от категории; стандартный безопасный лимит для большинства категорий — 2000 символов."
                ),
                "source": "WB Product Management API",
            },
            {
                "title": "Медиа и синхронизация",
                "detail": (
                    "После создания карточки синхронизация может идти до 30 минут. "
                    "Медиа добавляется отдельным методом /content/v3/media/save."
                ),
                "source": "WB Product Management API",
            },
            {
                "title": "Проверка ошибок",
                "detail": (
                    "Ответ 200 на создание еще не гарантирует успех. "
                    "Ошибки публикации нужно читать через /content/v2/cards/error/list."
                ),
                "source": "WB Product Management API",
            },
        ],
        "automationCoverage": [
            "URL -> nmId -> public source snapshot",
            "Автоподбор subjectID и seller template",
            "Автоматический перенос характеристик из source-card",
            "Автоматический отбор первых 4 source-фотографий по ссылке",
            "Автогенерация barcodes через WB API с локальным кэшем",
            "Сборка upload-ready draft и payload candidate",
            "Отправка карточки в WB через cards/upload",
            "Отправка media links через WB media API",
        ],
        "pendingAutomation": [
            "Проверка errors list после создания карточки",
            "Ретраи и журналирование шагов публикации",
            "Опциональная загрузка сгенерированных AI-фото вместо source links",
        ],
    }
