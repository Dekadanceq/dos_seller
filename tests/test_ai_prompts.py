import unittest

from backend.ai_prompts import (
    IMAGE_PROMPT_VERSION,
    build_image_edit_prompt,
    build_text_input,
    build_text_instructions,
)


class PromptRulesTests(unittest.TestCase):
    def test_text_rules_forbid_brand_and_store_mentions(self) -> None:
        prompt = build_text_instructions()
        self.assertIn("НЕЛЬЗЯ упоминать бренд", prompt)
        self.assertIn("название магазина", prompt)
        self.assertIn("перефразируй", prompt.lower())

    def test_image_prompt_requires_preserving_product(self) -> None:
        prompt = build_image_edit_prompt("Светлый минималистичный фон", photo_index=1)
        self.assertIn("Сохрани сам товар БЕЗ изменений", prompt)
        self.assertIn("НОВАЯ карточка для маркетплейса", prompt)
        self.assertIn("Нельзя повторять исходный layout", prompt)
        self.assertIn("Текстовые блоки на карточке тоже должны быть собраны заново", prompt)
        self.assertIn("Сценарий для слота 1", prompt)
        self.assertIn("MiraCYL", prompt)
        self.assertIn("Светлый минималистичный фон", prompt)

    def test_image_prompt_version_is_explicit(self) -> None:
        self.assertTrue(IMAGE_PROMPT_VERSION.startswith("2026-04-11"))

    def test_text_input_contains_source_description(self) -> None:
        prompt = build_text_input("Наушники", "Цвет: белый", "Исходное описание из карточки")
        self.assertIn("Исходное описание карточки", prompt)
        self.assertIn("Исходное описание из карточки", prompt)


if __name__ == "__main__":
    unittest.main()
