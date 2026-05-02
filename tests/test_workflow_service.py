import unittest
from unittest.mock import patch

from backend.ai_clients import AIRequestError
from backend.config import AppConfig
from backend.wb_api import WBRequestError
from backend.workflow_service import (
    IMAGE_BATCH_CACHE,
    IMAGE_SINGLE_CACHE,
    TEXT_RESULT_CACHE,
    apply_generated_text_to_draft_bundle,
    build_characteristics_verification,
    build_image_fallback_response,
    build_local_text_fallback,
    can_reuse_generated_image_batch,
    classify_ai_error,
    generate_image_set_with_fallback,
    generate_text_from_source_bundle,
    publish_draft_to_wb,
    repair_partial_generated_publish_batch,
    select_publish_media_urls,
    upload_generated_media_batch,
)


class WorkflowServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        TEXT_RESULT_CACHE.clear()
        IMAGE_BATCH_CACHE.clear()
        IMAGE_SINGLE_CACHE.clear()

    def test_classify_ai_error_detects_quota(self) -> None:
        message = "429 Too Many Requests: RESOURCE_EXHAUSTED - Quota exceeded for metric"
        self.assertEqual(classify_ai_error(message), "quota_exceeded")

    def test_build_image_fallback_response_preserves_input_image(self) -> None:
        response = build_image_fallback_response(
            "ZmFrZQ==",
            "image/png",
            source_photo={
                "sourcePhotoIndex": 1,
                "sourcePhotoUrl": "https://example.com/1.webp",
                "mimeType": "image/webp",
            },
            upstream_error="429 Too Many Requests",
        )
        self.assertEqual(response["status"], "fallback")
        self.assertEqual(response["mimeType"], "image/webp")
        self.assertEqual(response["fallbackReason"], "quota_exceeded")
        self.assertEqual(response["sourcePhoto"]["index"], 1)
        self.assertEqual(response["imageUrl"], "https://example.com/1.webp")

    def test_build_local_text_fallback_strips_brand_and_store(self) -> None:
        result = build_local_text_fallback(
            {
                "nmId": 10,
                "source": {
                    "title": "StoreX BrandX Набор полотенец",
                    "brand": "BrandX",
                    "supplier": "StoreX",
                    "subjectName": "Полотенца",
                    "characteristics": [{"name": "Комплектация", "value": "2 шт"}],
                },
            }
        )
        self.assertEqual(result["model"], "local-fallback")
        self.assertIn("Набор полотенец", result["title"])
        self.assertNotIn("BrandX", result["title"])

    def test_build_local_text_fallback_prefers_source_description_and_keeps_contents(self) -> None:
        result = build_local_text_fallback(
            {
                "nmId": 10,
                "source": {
                    "title": "StoreX BrandX Беспроводные наушники",
                    "brand": "BrandX",
                    "supplier": "StoreX",
                    "subjectName": "Наушники",
                    "description": (
                        "BrandX StoreX Беспроводные наушники подходят для музыки и звонков. "
                        "Совместимые с Айфон и другими устройствами, они удобно сидят и долго работают. "
                        "Поддерживают Bluetooth и быстрое подключение."
                    ),
                    "contents": ["Кейс", "Кабель"],
                    "characteristics": [{"name": "Комплектация", "value": "Кейс; Кабель"}],
                },
            }
        )

        self.assertEqual(result["status"], "fallback")
        self.assertNotIn("BrandX", result["description"])
        self.assertNotIn("StoreX", result["description"])
        self.assertIn("смартфон", result["description"].lower())
        self.assertIn("Комплектация", result["description"])

    def test_select_publish_media_urls_requires_at_least_four_items(self) -> None:
        with self.assertRaisesRegex(Exception, "минимум 4 фото"):
            select_publish_media_urls({"photos": ["1.webp", "2.webp", "3.webp"]})

    def test_can_reuse_generated_image_batch_requires_matching_source_urls(self) -> None:
        image_batch = {
            "items": [
                {
                    "status": "generated",
                    "model": "gemini-3.1-flash-image-preview",
                    "sourcePhoto": {"url": f"https://example.com/{index}.webp"},
                    "mimeType": "image/webp",
                    "data": "ZmFrZQ==",
                }
                for index in range(1, 5)
            ]
        }

        self.assertTrue(
            can_reuse_generated_image_batch(
                image_batch,
                {"photos": [f"https://example.com/{index}.webp" for index in range(1, 5)]},
                )
            )

    def test_can_reuse_generated_image_batch_rejects_fallback_slots(self) -> None:
        image_batch = {
            "items": [
                {
                    "status": "generated",
                    "model": "gemini-3.1-flash-image-preview",
                    "sourcePhoto": {"url": "https://example.com/1.webp"},
                    "mimeType": "image/webp",
                    "data": "ZmFrZQ==",
                },
                {
                    "status": "generated",
                    "model": "gemini-3.1-flash-image-preview",
                    "sourcePhoto": {"url": "https://example.com/2.webp"},
                    "mimeType": "image/webp",
                    "data": "ZmFrZQ==",
                },
                {
                    "status": "fallback",
                    "model": "source-image-fallback",
                    "sourcePhoto": {"url": "https://example.com/3.webp"},
                    "mimeType": "image/webp",
                    "data": "ZmFrZQ==",
                },
                {
                    "status": "generated",
                    "model": "gemini-3.1-flash-image-preview",
                    "sourcePhoto": {"url": "https://example.com/4.webp"},
                    "mimeType": "image/webp",
                    "data": "ZmFrZQ==",
                },
            ]
        }

        self.assertFalse(
            can_reuse_generated_image_batch(
                image_batch,
                {"photos": [f"https://example.com/{index}.webp" for index in range(1, 5)]},
            )
        )

    def test_build_characteristics_verification_counts_source_mapped_and_seller(self) -> None:
        result = build_characteristics_verification(
            source_characteristics=[
                {"name": "Цвет", "value": "белый"},
                {"name": "Модель", "value": "Pro"},
                {"name": "Вес", "value": "273 г"},
            ],
            mapped_characteristics=[
                {"status": "mapped", "templateId": 1, "uploadValue": ["белый"]},
                {"status": "mapped", "templateId": 2, "uploadValue": ["Pro"]},
                {"status": "unmatched", "templateId": None, "uploadValue": None},
            ],
            seller_card={
                "characteristics": [
                    {"name": "Цвет", "value": ["белый"]},
                    {"name": "Модель", "value": ["Pro"]},
                ]
            },
        )

        self.assertEqual(result["sourceCount"], 3)
        self.assertEqual(result["mappedCount"], 2)
        self.assertEqual(result["sellerCount"], 2)
        self.assertTrue(result["verified"])

    @patch("backend.workflow_service.fetch_source_photo_asset_from_source")
    @patch("backend.workflow_service.generate_image_with_fallback")
    def test_repair_partial_generated_publish_batch_repairs_failed_slot(
        self,
        mocked_generate_image_with_fallback,
        mocked_fetch_source_photo_asset_from_source,
    ) -> None:
        mocked_fetch_source_photo_asset_from_source.return_value = {
            "data": "ZmFrZQ==",
            "mimeType": "image/png",
            "sourcePhotoIndex": 3,
            "sourcePhotoUrl": "https://example.com/3.webp",
            "source": {"nmId": 221973010},
        }
        mocked_generate_image_with_fallback.return_value = {
            "status": "generated",
            "model": "gemini-3.1-flash-image-preview",
            "mimeType": "image/png",
            "data": "ZmFrZQ==",
            "sourcePhoto": {"url": "https://example.com/3.webp"},
        }

        result = repair_partial_generated_publish_batch(
            "https://global.wildberries.ru/catalog/221973010/detail.aspx",
            {"nmId": 221973010},
            "",
            {
                "status": "partial",
                "generatedCount": 3,
                "fallbackCount": 1,
                "sourceNmId": 221973010,
                "items": [
                    {
                        "status": "generated",
                        "model": "gemini-3.1-flash-image-preview",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": "https://example.com/1.webp"},
                    },
                    {
                        "status": "generated",
                        "model": "gemini-3.1-flash-image-preview",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": "https://example.com/2.webp"},
                    },
                    {
                        "status": "fallback",
                        "model": "source-image-fallback",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": "https://example.com/3.webp"},
                    },
                    {
                        "status": "generated",
                        "model": "gemini-3.1-flash-image-preview",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": "https://example.com/4.webp"},
                    },
                ],
            },
        )

        self.assertEqual(result["generatedCount"], 4)
        self.assertEqual(result["fallbackCount"], 0)
        mocked_generate_image_with_fallback.assert_called_once()

    @patch("backend.workflow_service.upload_card_media_file")
    def test_upload_generated_media_batch_uploads_four_binary_files(
        self,
        mocked_upload_card_media_file,
    ) -> None:
        mocked_upload_card_media_file.return_value = {"error": False}

        result = upload_generated_media_batch(
            999,
            {
                "status": "generated",
                "generatedCount": 4,
                "fallbackCount": 0,
                "selectedSourcePhotoUrls": [f"https://example.com/{index}.webp" for index in range(1, 5)],
                "items": [
                    {
                        "status": "generated",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": f"https://example.com/{index}.webp"},
                    }
                    for index in range(1, 5)
                ],
            },
        )

        self.assertEqual(result["uploadedCount"], 4)
        self.assertEqual(mocked_upload_card_media_file.call_count, 4)

    @patch("backend.workflow_service.generate_product_copy")
    def test_generate_text_from_source_bundle_uses_source_description(self, mocked_generate_product_copy) -> None:
        mocked_generate_product_copy.return_value = {
            "title": "Новый заголовок",
            "description": "Новое описание",
            "notes": [],
            "model": "gemini-2.5-flash",
        }

        result = generate_text_from_source_bundle(
            {
                "nmId": 1,
                "characteristicsText": "Цвет: белый",
                "source": {
                    "title": "Старый товар",
                    "description": "Исходное описание карточки",
                },
            }
        )

        self.assertEqual(result["status"], "generated")
        mocked_generate_product_copy.assert_called_once_with(
            "Старый товар",
            "Цвет: белый",
            "Исходное описание карточки",
        )

    @patch("backend.workflow_service.generate_image_variant")
    def test_generate_image_with_fallback_retries_transient_failure_once(
        self,
        mocked_generate_image_variant,
    ) -> None:
        from backend.workflow_service import generate_image_with_fallback

        mocked_generate_image_variant.side_effect = [
            AIRequestError("500 Internal Server Error"),
            {"mimeType": "image/png", "data": "ZmFrZQ==", "model": "gemini-3.1-flash-image-preview"},
        ]

        result = generate_image_with_fallback(
            "https://global.wildberries.ru/catalog/1/detail.aspx",
            "",
            photo_index=1,
            image_base64="ZmFrZQ==",
            mime_type="image/png",
            source_photo={
                "source": {"nmId": 1},
                "sourcePhotoIndex": 1,
                "sourcePhotoUrl": "https://example.com/1.webp",
                "mimeType": "image/png",
                "data": "ZmFrZQ==",
            },
            fallback_to_source=True,
            force_refresh=True,
        )

        self.assertEqual(result["status"], "generated")
        self.assertEqual(mocked_generate_image_variant.call_count, 2)
        self.assertTrue(any("со второй попытки" in note for note in result["notes"]))

    @patch("backend.workflow_service.generate_product_copy")
    def test_generate_text_from_source_bundle_reuses_cache(self, mocked_generate_product_copy) -> None:
        mocked_generate_product_copy.return_value = {
            "title": "Новый заголовок",
            "description": "Новое описание",
            "notes": [],
            "model": "gemini-2.5-flash",
        }

        bundle = {
            "nmId": 1,
            "characteristicsText": "Цвет: белый",
            "source": {
                "title": "Старый товар",
                "description": "Исходное описание карточки",
                "photoCount": 4,
            },
        }

        first = generate_text_from_source_bundle(bundle)
        second = generate_text_from_source_bundle(bundle)

        self.assertFalse(first["cacheHit"])
        self.assertTrue(second["cacheHit"])
        self.assertEqual(mocked_generate_product_copy.call_count, 1)

    @patch("backend.workflow_service.generate_product_copy_with_provider")
    @patch("backend.workflow_service.generate_product_copy")
    @patch("backend.workflow_service.load_config")
    def test_generate_text_from_source_bundle_falls_back_to_openai_after_gemini_error(
        self,
        mocked_load_config,
        mocked_generate_product_copy,
        mocked_generate_product_copy_with_provider,
    ) -> None:
        mocked_load_config.return_value = AppConfig(
            text_provider="gemini",
            openai_api_key="openai-key",
            openai_text_model="gpt-5.4",
            gemini_api_key="gemini-key",
            gemini_text_model="gemini-2.5-flash",
            gemini_image_model="gemini-3.1-flash-image-preview",
            wb_api_token=None,
        )
        mocked_generate_product_copy.side_effect = AIRequestError("Gemini timeout")
        mocked_generate_product_copy_with_provider.return_value = {
            "title": "Новый заголовок",
            "description": "Описание через OpenAI",
            "notes": [],
            "model": "gpt-5.4",
        }

        result = generate_text_from_source_bundle(
            {
                "nmId": 1,
                "characteristicsText": "Цвет: белый",
                "source": {
                    "title": "Старый товар",
                    "description": "Исходное описание карточки",
                },
            }
        )

        self.assertEqual(result["status"], "generated")
        self.assertEqual(result["fallbackProvider"], "openai")
        self.assertEqual(result["model"], "gpt-5.4")
        self.assertIn("OpenAI", result["notes"][0])

    @patch("backend.workflow_service.generate_image_with_fallback")
    @patch("backend.workflow_service.fetch_source_photo_asset_from_source")
    def test_generate_image_set_with_fallback_uses_first_four_source_photos(
        self,
        mocked_fetch_source_photo,
        mocked_generate_image,
    ) -> None:
        mocked_fetch_source_photo.side_effect = [
            {
                "sourcePhotoUrl": f"https://example.com/{index}.webp",
                "sourcePhotoIndex": index,
                "mimeType": "image/webp",
                "data": f"base64-{index}",
            }
            for index in range(1, 5)
        ]
        mocked_generate_image.side_effect = [
            {"status": "generated", "model": "gemini-3.1", "photoIndex": index}
            for index in range(1, 5)
        ]

        result = generate_image_set_with_fallback(
            "https://global.wildberries.ru/catalog/1/detail.aspx",
            "Новый стиль",
            {
                "photos": [
                    "1.webp",
                    "2.webp",
                    "3.webp",
                    "4.webp",
                    "5.webp",
                ]
            },
        )

        self.assertEqual(result["status"], "generated")
        self.assertEqual(result["generatedCount"], 4)
        self.assertEqual(result["totalCount"], 4)
        self.assertEqual(result["selectedSourcePhotoUrls"], ["1.webp", "2.webp", "3.webp", "4.webp"])
        self.assertEqual(mocked_generate_image.call_count, 4)

    @patch("backend.workflow_service.generate_image_with_fallback")
    @patch("backend.workflow_service.fetch_source_photo_asset_from_source")
    def test_generate_image_set_with_fallback_reuses_cache(
        self,
        mocked_fetch_source_photo,
        mocked_generate_image,
    ) -> None:
        mocked_fetch_source_photo.side_effect = [
            {
                "sourcePhotoUrl": f"https://example.com/{index}.webp",
                "sourcePhotoIndex": index,
                "mimeType": "image/webp",
                "data": f"base64-{index}",
            }
            for index in range(1, 5)
        ]
        mocked_generate_image.side_effect = [
            {"status": "generated", "model": "gemini-3.1", "photoIndex": index}
            for index in range(1, 5)
        ]

        source = {
            "nmId": 1,
            "photos": ["1.webp", "2.webp", "3.webp", "4.webp"],
        }
        first = generate_image_set_with_fallback("https://global.wildberries.ru/catalog/1/detail.aspx", "Стиль A", source)
        second = generate_image_set_with_fallback("https://global.wildberries.ru/catalog/1/detail.aspx", "Стиль A", source)

        self.assertFalse(first["cacheHit"])
        self.assertTrue(second["cacheHit"])
        self.assertEqual(mocked_generate_image.call_count, 4)

    def test_apply_generated_text_to_draft_bundle_updates_payload_candidate(self) -> None:
        bundle = {
            "source": {
                "brand": "BrandX",
                "supplier": "StoreX",
                "subjectId": 593,
                "subjectName": "Наушники",
            },
            "draft": {
                "title": "Старый заголовок",
                "description": "Старое описание",
            },
            "uploadReadiness": {
                "ready": True,
                "warnings": [],
                "blockers": [],
            },
            "uploadPayloadCandidate": [
                {
                    "variants": [
                        {
                            "title": "Старый заголовок",
                            "description": "Старое описание",
                        }
                    ]
                }
            ],
        }

        updated = apply_generated_text_to_draft_bundle(
            bundle,
            {
                "title": "StoreX BrandX Беспроводные наушники",
                "description": "Переписанное описание без бренда.",
            },
        )

        self.assertEqual(updated["draft"]["title"], "Беспроводные наушники")
        self.assertEqual(updated["draft"]["description"], "Переписанное описание без бренда.")
        self.assertEqual(
            updated["uploadPayloadCandidate"][0]["variants"][0]["description"],
            "Переписанное описание без бренда.",
        )

    def test_apply_generated_text_to_draft_bundle_truncates_description_to_wb_limit(self) -> None:
        long_description = ("Подробное описание товара без брендов и магазинов. " * 80).strip()
        bundle = {
            "source": {
                "brand": "BrandX",
                "supplier": "StoreX",
                "subjectId": 593,
                "subjectName": "Наушники",
            },
            "draft": {
                "title": "Старый заголовок",
                "description": "Старое описание",
            },
            "uploadReadiness": {
                "ready": True,
                "warnings": [],
                "blockers": [],
            },
            "uploadPayloadCandidate": [
                {
                    "variants": [
                        {
                            "title": "Старый заголовок",
                            "description": "Старое описание",
                        }
                    ]
                }
            ],
        }

        updated = apply_generated_text_to_draft_bundle(
            bundle,
            {
                "title": "Новый заголовок",
                "description": long_description,
            },
        )

        self.assertLessEqual(len(updated["draft"]["description"]), 2000)
        self.assertTrue(updated["draft"]["descriptionTrimmed"])
        self.assertEqual(updated["draft"]["descriptionLimit"], 2000)
        self.assertIn("2000", updated["uploadReadiness"]["warnings"][0])

    @patch("backend.workflow_service.append_workflow_log")
    @patch("backend.workflow_service.append_workflow_history")
    @patch("backend.workflow_service.verify_uploaded_media_presence")
    @patch("backend.workflow_service.upload_generated_media_batch")
    @patch("backend.workflow_service.update_product_cards")
    @patch("backend.workflow_service.find_product_errors_by_vendor_code")
    @patch("backend.workflow_service.find_product_card_by_vendor_code")
    @patch("backend.workflow_service.upload_product_cards")
    @patch("backend.workflow_service.prepare_generated_publish_batch")
    @patch("backend.workflow_service.build_draft")
    def test_publish_draft_to_wb_uploads_generated_batch(
        self,
        mocked_build_draft,
        mocked_prepare_generated_publish_batch,
        mocked_upload_cards,
        mocked_find_card,
        mocked_find_errors,
        mocked_update_cards,
        mocked_upload_generated_media_batch,
        mocked_verify_uploaded_media_presence,
        _mocked_history,
        _mocked_log,
    ) -> None:
        mocked_build_draft.return_value = {
            "nmId": 221973010,
            "source": {
                "photos": ["1.webp", "2.webp", "3.webp", "4.webp", "5.webp"],
            },
            "draft": {
                "vendorCode": "IZB-WB-221973010",
            },
            "uploadReadiness": {
                "ready": True,
                "blockers": [],
                "warnings": [],
            },
            "uploadPayloadCandidate": [{"subjectID": 593, "variants": []}],
        }
        mocked_prepare_generated_publish_batch.return_value = {
            "status": "generated",
            "generatedCount": 4,
            "fallbackCount": 0,
            "selectedSourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [
                {
                    "status": "generated",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": f"{index}.webp"},
                }
                for index in range(1, 5)
            ],
        }
        mocked_upload_cards.return_value = {"error": False}
        mocked_update_cards.return_value = {"error": False}
        mocked_find_card.side_effect = [
            None,
            {
                "nmID": 999,
                "imtID": 1000,
                "subjectID": 593,
                "subjectName": "Наушники",
                "vendorCode": "IZB-WB-221973010",
                "title": "Тестовая карточка",
                "createdAt": "2026-04-10T00:00:00Z",
                "updatedAt": "2026-04-10T00:00:00Z",
            },
        ]
        mocked_find_errors.return_value = []
        mocked_upload_generated_media_batch.return_value = {
            "status": "uploaded",
            "uploadedCount": 4,
            "generatedCount": 4,
            "fallbackCount": 0,
            "batchStatus": "generated",
            "reusedGeneratedBatch": True,
            "sourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [],
        }
        mocked_verify_uploaded_media_presence.return_value = {
            "verified": True,
            "photoCount": 4,
            "card": {"photos": [{"big": "1.webp"}]},
        }

        result = publish_draft_to_wb(
            "https://global.wildberries.ru/catalog/221973010/detail.aspx",
            generated_image_payload=mocked_prepare_generated_publish_batch.return_value,
        )

        self.assertEqual(result["publish"]["status"], "published")
        self.assertEqual(result["publish"]["selectedMediaCount"], 4)
        self.assertEqual(result["publish"]["generatedMediaCount"], 4)
        self.assertTrue(result["publish"]["mediaVerification"]["verified"])
        mocked_upload_generated_media_batch.assert_called_once()
        mocked_update_cards.assert_not_called()

    @patch("backend.workflow_service.append_workflow_log")
    @patch("backend.workflow_service.append_workflow_history")
    @patch("backend.workflow_service.verify_uploaded_media_presence")
    @patch("backend.workflow_service.upload_generated_media_batch")
    @patch("backend.workflow_service.update_product_cards")
    @patch("backend.workflow_service.find_product_errors_by_vendor_code")
    @patch("backend.workflow_service.find_recent_published_nm_id")
    @patch("backend.workflow_service.upload_product_cards")
    @patch("backend.workflow_service.prepare_generated_publish_batch")
    @patch("backend.workflow_service.find_product_card_by_vendor_code")
    @patch("backend.workflow_service.build_draft")
    def test_publish_draft_to_wb_recovers_existing_card_by_local_log_when_vendor_code_conflicts(
        self,
        mocked_build_draft,
        mocked_find_product_card_by_vendor_code,
        mocked_prepare_generated_publish_batch,
        mocked_upload_product_cards,
        mocked_find_recent_published_nm_id,
        mocked_find_errors,
        mocked_update_cards,
        mocked_upload_generated_media_batch,
        mocked_verify_uploaded_media_presence,
        _mocked_history,
        _mocked_log,
    ) -> None:
        mocked_build_draft.return_value = {
            "nmId": 221973010,
            "source": {
                "photos": ["1.webp", "2.webp", "3.webp", "4.webp", "5.webp"],
            },
            "draft": {
                "vendorCode": "IZB-WB-221973010",
            },
            "uploadReadiness": {
                "ready": True,
                "blockers": [],
                "warnings": [],
            },
            "uploadPayloadCandidate": [{"subjectID": 593, "variants": []}],
        }
        recovered_card = {
            "nmID": 955750931,
            "imtID": 1514739571,
            "subjectID": 593,
            "subjectName": "Наушники",
            "vendorCode": "IZB-WB-221973010",
            "title": "Наушники",
            "sizes": [{"chrtID": 1436855669, "techSize": "0", "wbSize": "", "skus": ["2050374354627"]}],
        }
        mocked_find_product_card_by_vendor_code.side_effect = [
            None,
            recovered_card,
            recovered_card,
        ]
        mocked_prepare_generated_publish_batch.return_value = {
            "status": "generated",
            "generatedCount": 4,
            "fallbackCount": 0,
            "selectedSourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [
                {
                    "status": "generated",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": f"{index}.webp"},
                }
                for index in range(1, 5)
            ],
        }
        mocked_upload_product_cards.side_effect = WBRequestError(
            '400 Bad Request: {"data":null,"error":true,"errorText":"bad request; Unexpected the specified card\'s vendor code is used in other cards","additionalErrors":{}}'
        )
        mocked_find_recent_published_nm_id.return_value = 955750931
        mocked_find_errors.return_value = []
        mocked_update_cards.return_value = {"error": False}
        mocked_upload_generated_media_batch.return_value = {
            "status": "uploaded",
            "uploadedCount": 4,
            "generatedCount": 4,
            "fallbackCount": 0,
            "batchStatus": "generated",
            "reusedGeneratedBatch": True,
            "sourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [],
        }
        mocked_verify_uploaded_media_presence.return_value = {
            "verified": True,
            "photoCount": 4,
            "card": {"photos": [{"big": "1.webp"}]},
        }

        result = publish_draft_to_wb(
            "https://global.wildberries.ru/catalog/221973010/detail.aspx",
            generated_image_payload=mocked_prepare_generated_publish_batch.return_value,
        )

        self.assertEqual(result["publish"]["status"], "updated")
        self.assertEqual(result["publish"]["card"]["nmId"], 955750931)
        mocked_update_cards.assert_called_once()

    @patch("backend.workflow_service.find_recent_published_nm_id")
    @patch("backend.workflow_service.upload_product_cards")
    @patch("backend.workflow_service.prepare_generated_publish_batch")
    @patch("backend.workflow_service.find_product_card_by_vendor_code")
    @patch("backend.workflow_service.build_draft")
    def test_publish_draft_to_wb_raises_clear_error_when_vendor_code_conflicts_but_card_is_missing(
        self,
        mocked_build_draft,
        mocked_find_product_card_by_vendor_code,
        mocked_prepare_generated_publish_batch,
        mocked_upload_product_cards,
        mocked_find_recent_published_nm_id,
    ) -> None:
        mocked_build_draft.return_value = {
            "nmId": 221973010,
            "source": {
                "photos": ["1.webp", "2.webp", "3.webp", "4.webp", "5.webp"],
            },
            "draft": {
                "vendorCode": "IZB-WB-221973010",
            },
            "uploadReadiness": {
                "ready": True,
                "blockers": [],
                "warnings": [],
            },
            "uploadPayloadCandidate": [{"subjectID": 593, "variants": []}],
        }
        mocked_find_product_card_by_vendor_code.return_value = None
        mocked_prepare_generated_publish_batch.return_value = {
            "status": "generated",
            "generatedCount": 4,
            "fallbackCount": 0,
            "selectedSourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [
                {
                    "status": "generated",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": f"{index}.webp"},
                }
                for index in range(1, 5)
            ],
        }
        mocked_upload_product_cards.side_effect = WBRequestError(
            '400 Bad Request: {"data":null,"error":true,"errorText":"bad request; Unexpected the specified card\'s vendor code is used in other cards","additionalErrors":{}}'
        )
        mocked_find_recent_published_nm_id.return_value = 955750931

        with self.assertRaisesRegex(
            WBRequestError,
            "seller API не отдает эту карточку",
        ):
            publish_draft_to_wb(
                "https://global.wildberries.ru/catalog/221973010/detail.aspx",
                generated_image_payload=mocked_prepare_generated_publish_batch.return_value,
            )

    @patch("backend.workflow_service.append_workflow_log")
    @patch("backend.workflow_service.append_workflow_history")
    @patch("backend.workflow_service.verify_uploaded_media_presence")
    @patch("backend.workflow_service.upload_generated_media_batch")
    @patch("backend.workflow_service.update_product_cards")
    @patch("backend.workflow_service.find_product_errors_by_vendor_code")
    @patch("backend.workflow_service.find_product_card_by_vendor_code")
    @patch("backend.workflow_service.prepare_generated_publish_batch")
    @patch("backend.workflow_service.build_draft")
    def test_publish_draft_to_wb_updates_existing_card_before_media(
        self,
        mocked_build_draft,
        mocked_prepare_generated_publish_batch,
        mocked_find_product_card_by_vendor_code,
        mocked_find_errors,
        mocked_update_product_cards,
        mocked_upload_generated_media_batch,
        mocked_verify_uploaded_media_presence,
        _mocked_history,
        _mocked_log,
    ) -> None:
        mocked_build_draft.return_value = {
            "nmId": 386297939,
            "source": {"subjectId": 593, "photos": ["1.webp", "2.webp", "3.webp", "4.webp"]},
            "draft": {
                "vendorCode": "IZB-WB-386297939",
                "brand": "без бренда",
                "title": "Наушники",
                "description": "Описание",
                "dimensions": {"length": 20, "width": 10, "height": 5, "weightBrutto": 0.5},
                "characteristics": [{"status": "mapped", "templateId": 14177449, "uploadValue": ["белый"]}],
                "sizes": [{"price": 18900, "skus": ["generated"], "techSize": "", "wbSize": ""}],
            },
            "uploadReadiness": {"ready": True, "blockers": [], "warnings": []},
            "uploadPayloadCandidate": [{"subjectID": 593, "variants": []}],
        }
        mocked_prepare_generated_publish_batch.return_value = {
            "status": "generated",
            "generatedCount": 4,
            "fallbackCount": 0,
            "selectedSourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [
                {
                    "status": "generated",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": f"{index}.webp"},
                }
                for index in range(1, 5)
            ],
        }
        existing_card = {
            "nmID": 957293421,
            "imtID": 1514739571,
            "subjectID": 593,
            "subjectName": "Наушники",
            "vendorCode": "IZB-WB-386297939",
            "title": "Старое название",
            "sizes": [{"chrtID": 1436855669, "techSize": "0", "wbSize": "", "skus": ["2050374354627"]}],
            "createdAt": "2026-04-11T00:00:00Z",
            "updatedAt": "2026-04-11T00:00:00Z",
        }
        mocked_find_product_card_by_vendor_code.return_value = existing_card
        mocked_find_errors.return_value = []
        mocked_update_product_cards.return_value = {"error": False}
        mocked_upload_generated_media_batch.return_value = {
            "status": "uploaded",
            "uploadedCount": 4,
            "generatedCount": 4,
            "fallbackCount": 0,
            "batchStatus": "generated",
            "reusedGeneratedBatch": True,
            "sourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [],
        }
        mocked_verify_uploaded_media_presence.return_value = {
            "verified": True,
            "photoCount": 4,
            "card": {"photos": [{"big": "1.webp"}]},
        }

        result = publish_draft_to_wb(
            "https://global.wildberries.ru/catalog/386297939/detail.aspx",
            generated_image_payload=mocked_prepare_generated_publish_batch.return_value,
        )

        self.assertEqual(result["publish"]["status"], "updated")
        self.assertEqual(result["publish"]["card"]["nmId"], 957293421)
        mocked_update_product_cards.assert_called_once()
        update_payload = mocked_update_product_cards.call_args.args[0]
        self.assertEqual(update_payload[0]["nmID"], 957293421)
        self.assertEqual(update_payload[0]["vendorCode"], "IZB-WB-386297939")
        self.assertEqual(update_payload[0]["sizes"][0]["chrtID"], 1436855669)
        self.assertNotIn("price", update_payload[0]["sizes"][0])

    @patch("backend.workflow_service.build_draft")
    @patch("backend.workflow_service.append_workflow_log")
    def test_publish_draft_to_wb_returns_blocked_when_draft_not_ready(
        self,
        mocked_append_workflow_log,
        mocked_build_draft,
    ) -> None:
        mocked_build_draft.return_value = {
            "source": {"photos": ["1.webp", "2.webp", "3.webp", "4.webp"]},
            "draft": {"vendorCode": "IZB-WB-1"},
            "uploadReadiness": {
                "ready": False,
                "blockers": ["Не хватает dimensions.length"],
                "warnings": [],
            },
            "uploadPayloadCandidate": None,
        }

        result = publish_draft_to_wb("https://global.wildberries.ru/catalog/1/detail.aspx")
        self.assertEqual(result["publish"]["status"], "blocked")
        self.assertIn("Не хватает dimensions.length", result["publish"]["blockers"])
        mocked_append_workflow_log.assert_called_once()
        self.assertEqual(mocked_append_workflow_log.call_args.args[0]["status"], "blocked")

    @patch("backend.workflow_service.prepare_generated_publish_batch")
    @patch("backend.workflow_service.append_workflow_history")
    @patch("backend.workflow_service.append_workflow_log")
    @patch("backend.workflow_service.verify_uploaded_media_presence")
    @patch("backend.workflow_service.upload_generated_media_batch")
    @patch("backend.workflow_service.update_product_cards")
    @patch("backend.workflow_service.find_product_errors_by_vendor_code")
    @patch("backend.workflow_service.find_product_card_by_vendor_code")
    @patch("backend.workflow_service.build_draft")
    def test_publish_draft_to_wb_regenerates_stale_frontend_batch_before_blocking(
        self,
        mocked_build_draft,
        mocked_find_product_card_by_vendor_code,
        mocked_find_errors,
        mocked_update_product_cards,
        mocked_upload_generated_media_batch,
        mocked_verify_uploaded_media_presence,
        _mocked_log,
        _mocked_history,
        mocked_prepare_generated_publish_batch,
    ) -> None:
        mocked_build_draft.return_value = {
            "source": {
                "nmId": 221973010,
                "photos": ["1.webp", "2.webp", "3.webp", "4.webp"],
            },
            "draft": {"vendorCode": "IZB-WB-221973010"},
            "uploadReadiness": {
                "ready": True,
                "blockers": [],
                "warnings": [],
            },
            "uploadPayloadCandidate": [{"subjectID": 593, "variants": []}],
        }
        mocked_find_product_card_by_vendor_code.return_value = {
            "nmID": 955750931,
            "imtID": 1514739571,
            "subjectID": 593,
            "subjectName": "Наушники",
            "vendorCode": "IZB-WB-221973010",
            "sizes": [{"chrtID": 1436855669, "techSize": "0", "wbSize": "", "skus": ["2050374354627"]}],
        }
        mocked_find_errors.return_value = []
        mocked_update_product_cards.return_value = {"error": False}
        mocked_upload_generated_media_batch.return_value = {
            "status": "uploaded",
            "uploadedCount": 4,
            "generatedCount": 4,
            "fallbackCount": 0,
            "batchStatus": "generated",
            "reusedGeneratedBatch": False,
            "sourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [],
        }
        mocked_verify_uploaded_media_presence.return_value = {
            "verified": True,
            "photoCount": 4,
            "card": {"photos": [{"big": "1.webp"}]},
        }
        mocked_prepare_generated_publish_batch.return_value = {
            "status": "generated",
            "generatedCount": 4,
            "fallbackCount": 0,
            "selectedSourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [
                {
                    "status": "generated",
                    "model": "gemini-3.1-flash-image-preview",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": f"{index}.webp"},
                }
                for index in range(1, 5)
            ],
        }

        result = publish_draft_to_wb(
            "https://global.wildberries.ru/catalog/221973010/detail.aspx",
            generated_image_payload={
                "sourceNmId": 221973010,
                "items": [
                    {
                        "status": "generated",
                        "model": "gemini-3.1-flash-image-preview",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": "1.webp"},
                    },
                    {
                        "status": "generated",
                        "model": "gemini-3.1-flash-image-preview",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": "2.webp"},
                    },
                    {
                        "status": "fallback",
                        "model": "source-image-fallback",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": "3.webp"},
                    },
                    {
                        "status": "generated",
                        "model": "gemini-3.1-flash-image-preview",
                        "mimeType": "image/png",
                        "data": "ZmFrZQ==",
                        "sourcePhoto": {"url": "4.webp"},
                    },
                ],
            },
        )

        self.assertEqual(result["publish"]["status"], "updated")
        mocked_prepare_generated_publish_batch.assert_called_once()
        mocked_upload_generated_media_batch.assert_called_once()

    @patch("backend.workflow_service.prepare_generated_publish_batch")
    @patch("backend.workflow_service.build_draft")
    def test_publish_draft_to_wb_blocks_fallback_photo_batch_after_server_prepare(
        self,
        mocked_build_draft,
        mocked_prepare_generated_publish_batch,
    ) -> None:
        mocked_build_draft.return_value = {
            "source": {
                "nmId": 221973010,
                "photos": ["1.webp", "2.webp", "3.webp", "4.webp"],
            },
            "draft": {"vendorCode": "IZB-WB-221973010"},
            "uploadReadiness": {
                "ready": True,
                "blockers": [],
                "warnings": [],
            },
            "uploadPayloadCandidate": [{"subjectID": 593, "variants": []}],
        }
        mocked_prepare_generated_publish_batch.return_value = {
            "status": "partial",
            "generatedCount": 3,
            "fallbackCount": 1,
            "selectedSourcePhotoUrls": ["1.webp", "2.webp", "3.webp", "4.webp"],
            "items": [
                {
                    "status": "generated",
                    "model": "gemini-3.1-flash-image-preview",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": "1.webp"},
                },
                {
                    "status": "generated",
                    "model": "gemini-3.1-flash-image-preview",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": "2.webp"},
                },
                {
                    "status": "fallback",
                    "model": "source-image-fallback",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": "3.webp"},
                },
                {
                    "status": "generated",
                    "model": "gemini-3.1-flash-image-preview",
                    "mimeType": "image/png",
                    "data": "ZmFrZQ==",
                    "sourcePhoto": {"url": "4.webp"},
                },
            ],
        }

        result = publish_draft_to_wb(
            "https://global.wildberries.ru/catalog/221973010/detail.aspx",
            generated_image_payload=None,
        )

        self.assertEqual(result["publish"]["status"], "blocked")
        self.assertIn("Публикация остановлена", result["publish"]["message"])
        self.assertIn(
            "Слот 3 не прошел AI-редизайн и сейчас содержит fallback/source-фото.",
            result["publish"]["blockers"],
        )
        mocked_prepare_generated_publish_batch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
