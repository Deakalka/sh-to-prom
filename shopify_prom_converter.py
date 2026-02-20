import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import pandas as pd
import re
import os
import time
import csv
import threading # Для запуску обробки в окремому потоці
import queue     # Для передачі повідомлень з потоку в GUI
import sys       # Для перевірки імпорту google.generativeai

# --- Клас для інкапсуляції логіки обробки ---
# Цей клас містить адаптовану версію вашого скрипту
class ShopifyToPromConverter:
    def __init__(self, logger_func, progress_callback=None):
        self.logger_func = logger_func
        self.progress_callback = progress_callback
        
        # --- КОНФІГУРАЦІЯ (частина буде передана з GUI) ---
        self.GENERATION_CONFIG_GEMINI = {
            "temperature": 0.6, "top_p": 0.95, "top_k": 40, "max_output_tokens": 100, # Збільшено для кращих описів
        }
        self.SAFETY_SETTINGS_GEMINI = [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
        ]
        self.gemini_model_instance = None

        # --- Інша Конфігурація (з вашого скрипту) ---
        self.DEFAULT_PROM_CURRENCY = "UAH"
        self.DEFAULT_PROM_UNIT = "шт."
        self.DEFAULT_PROM_PRODUCT_TYPE = "r" 
        self.DEFAULT_PROM_COUNTRY_MANUFACTURER = "Україна" 
        self.DEFAULT_PROM_AVAILABILITY_IN_STOCK = "+" 
        self.DEFAULT_PROM_AVAILABILITY_OUT_OF_STOCK = "-" 
        self.DEFAULT_PROM_CATEGORY_ID = "" 
        self.DEFAULT_PROM_CATEGORY_URL = "" 
        self.PROM_DESCRIPTION_LIMIT_MAIN = 280 # Збільшено
        self.PROM_SEO_DESCRIPTION_LIMIT = 300 
        self.PRODUCT_UNIQUE_ID_COUNTER_START = 100000000 
        self.GROUP_ID_COUNTER_START = 1000 

        self.CHARACTERISTIC_MAPPING = [
            {'prom_name': 'Колір', 'shopify_metafield': 'Колір (product.metafields.custom.kolor)', 'unit': ''},
            {'prom_name': 'Матеріал', 'shopify_metafield': 'Матеріал (product.metafields.custom.materia)', 'unit': ''},
            {'prom_name': 'Теплова потужність', 'shopify_metafield': 'Теплова потужність (product.metafields.custom.moc_grzewna)', 'unit': 'Вт'},
            {'prom_name': 'Прихований монтаж', 'shopify_metafield': 'Можливість прихованого монтажу (product.metafields.custom.mo_liwo_ukrytego_montowania)', 'unit': ''},
            {'prom_name': 'Підключення', 'shopify_metafield': 'Підключення електрики (product.metafields.custom.pod_czenie_do_pr_du)', 'unit': ''},
            {'prom_name': 'Клас захисту', 'shopify_metafield': 'Клас захисту (product.metafields.custom.klasa_ochrony)', 'unit': ''},
            {'prom_name': 'Покриття', 'shopify_metafield': 'Покриття (product.metafields.custom.pow_oka)', 'unit': ''},
            {'prom_name': 'Тип (конструкція)', 'shopify_metafield': 'Тип (product.metafields.custom.rodzaj)', 'unit': ''},
            {'prom_name': 'Ступінь захисту IP', 'shopify_metafield': 'Ступінь захисту (product.metafields.custom.stopie_ochrony)', 'unit': ''},
        ]
        self.MAX_CHARACTERISTIC_BLOCKS_PROM = 15

        # --- ЗАГОЛОВКИ PROM.UA (З ОФІЦІЙНОГО ШАБЛОНУ, виправлені та доповнені) ---
        self.CHAR_NAME_HEADER = "Название_Характеристики"
        self.CHAR_UNIT_HEADER = "Измерение_Характеристики"
        self.CHAR_VALUE_HEADER = "Значение_Характеристики"
        
        # Базові заголовки
        base_headers = [
            "Код_товара", "Название_позиции", "Поисковые_запросы", "Описание", "Тип_товара", 
            "Цена", "Цена от", "Ярлык", "HTML_заголовок", "HTML_описание", "HTML_ключевые_слова", 
            "Валюта", "Скидка", "Cрок действия скидки от", "Cрок действия скидки до", 
            "Единица_измерения", "Минимальный_объем_заказа", "Оптовая_цена", "Минимальный_заказ_опт", 
            "Ссылка_изображения", "Наличие", "Количество", "Производитель", "Страна_производитель", 
            "Номер_группы", "Адрес_подраздела", "Возможность_поставки", "Срок_поставки", 
            "Способ_упаковки", "Личные_заметки", "Продукт_на_сайте", "Идентификатор_товара", 
            "Уникальный_идентификатор", "Идентификатор_подраздела", "Идентификатор_группы", 
            "Подарки", "Сопутствующие", "ID_группы_разновидностей",
            # Додаткові важливі поля (з вашого скрипту)
            "Код_маркування_(GTIN)", "Номер_пристрою_(MPN)",
            "Вага,кг", "Ширина,см", "Висота,см", "Довжина,см"
        ]
        # Додаємо заголовки для характеристик
        char_headers_block = []
        for _ in range(self.MAX_CHARACTERISTIC_BLOCKS_PROM):
            char_headers_block.extend([self.CHAR_NAME_HEADER, self.CHAR_UNIT_HEADER, self.CHAR_VALUE_HEADER])
        
        self.prom_headers_official = base_headers + char_headers_block

    def _log(self, message, level="INFO"):
        self.logger_func(message, level)

    def _setup_gemini(self, api_key):
        try:
            import google.generativeai as genai 
        except ImportError:
            self._log("Бібліотеку google.generativeai не знайдено. Встановіть її: pip install google-generativeai", "ERROR")
            self.gemini_model_instance = None
            return

        if api_key and api_key.strip() and api_key != "______": # Додано перевірку на placeholder
            try:
                genai.configure(api_key=api_key)
                self.gemini_model_instance = genai.GenerativeModel(
                    model_name="gemini-1.5-flash-latest",
                    generation_config=self.GENERATION_CONFIG_GEMINI,
                    safety_settings=self.SAFETY_SETTINGS_GEMINI
                )
                self._log("Модель Gemini успішно налаштована.", "SUCCESS")
            except Exception as e:
                self._log(f"Помилка налаштування Gemini API: {e}", "ERROR")
                self.gemini_model_instance = None
        else:
            self._log("GEMINI_API_KEY не вказано або вказано некоректно. Генерація описів через ШІ буде вимкнена.", "WARNING")
            self.gemini_model_instance = None
            
    def clean_html_basic(self, html_content):
        if pd.isna(html_content) or not isinstance(html_content, str): return ""
        text_content = re.sub(r'<[^>]+>', '', html_content)
        return re.sub(r'\s+', ' ', text_content).strip()

    def smart_truncate(self, text_content, max_length):
        if not text_content or len(text_content) <= max_length: return text_content
        # Обрізаємо до останнього повного речення, якщо можливо
        truncated_text = text_content[:max_length]
        end_punctuation = ['.', '!', '?']
        last_punct_index = -1
        for punct in end_punctuation:
            idx = truncated_text.rfind(punct)
            if idx > last_punct_index: last_punct_index = idx
        
        if last_punct_index != -1 and last_punct_index > max_length * 0.7: # Якщо крапка не надто на початку
            return truncated_text[:last_punct_index + 1]
        else: # Інакше обрізаємо по останньому пробілу
            last_space_index = truncated_text.rfind(' ')
            if last_space_index != -1 and last_space_index > max_length * 0.7:
                 return truncated_text[:last_space_index] + "..."
            return text_content[:max_length-3] + "..." if max_length > 3 else text_content[:max_length]

    def generate_description_with_gemini(self, full_html_desc, prod_title, char_limit=250):
        if not self.gemini_model_instance:
            return self.smart_truncate(self.clean_html_basic(full_html_desc), char_limit)
        
        cleaned_desc = self.clean_html_basic(full_html_desc)
        if not cleaned_desc: return ""
        
        # Скорочуємо вхідний текст, щоб не перевищити ліміти Gemini і зробити запит більш сфокусованим
        input_for_gemini = cleaned_desc[:2000] # Ліміт для контексту
        
        prompt = f"""Створи короткий, привабливий та інформативний опис для товару "{prod_title}" на основі цих даних:
        ---
        {input_for_gemini}
        ---
        Опис має бути українською мовою. Довжина опису: приблизно {int(char_limit*0.9)}-{char_limit} символів.
        Уникай HTML-тегів. Зосередься на ключових перевагах та характеристиках товару. 
        Не повторюй назву товару на початку опису, якщо вона вже є в prod_title.
        Поверни лише сам опис.
        Приклад хорошого опису: "Елегантна керамічна ваза висотою 30 см. Ідеально підходить для сучасних інтер'єрів. Міцний матеріал та унікальний дизайн."
        """
        self._log(f"Звернення до Gemini для: {prod_title}...")
        try:
            if 'google.generativeai' not in sys.modules:
                 self._log("Модуль google.generativeai не імпортовано. Обробка без Gemini.", "WARNING")
                 return self.smart_truncate(cleaned_desc, char_limit)

            response = self.gemini_model_instance.generate_content(prompt)
            # Додаємо невелику затримку, як у вашому оригінальному скрипті, для уникнення Rate Limit
            time.sleep(3) # Зменшено з 6 до 3, можна налаштувати
            
            if response.parts:
                generated_text = response.text.strip()
                self._log(f"Gemini згенерував для '{prod_title}': '{generated_text[:100]}...'", "DEBUG")
                return self.smart_truncate(generated_text, char_limit)
            else:
                feedback_msg = 'N/A'
                if hasattr(response, 'prompt_feedback') and response.prompt_feedback:
                    feedback_msg = str(response.prompt_feedback)
                self._log(f"Помилка Gemini (немає тексту) для '{prod_title}'. Feedback: {feedback_msg}", "ERROR")
                return self.smart_truncate(cleaned_desc, char_limit)
        except Exception as e:
            self._log(f"Помилка Gemini API для '{prod_title}': {e}.", "ERROR")
            return self.smart_truncate(cleaned_desc, char_limit)

    def parse_dim_to_cm(self, dim_str):
        if pd.isna(dim_str) or not isinstance(dim_str, str): return ""
        # Шукаємо числа, можливо з крапкою або комою як десятковим роздільником
        match = re.search(r'(\d+[\s,\.]*\d*|\d+)', str(dim_str))
        if match:
            # Очищуємо знайдене значення від усього, крім цифр та крапки (кома замінюється на крапку)
            cleaned_num_str = re.sub(r'[^\d.]', '', match.group(1).replace(',', '.'))
            try: 
                val_mm = float(cleaned_num_str)
                # Припускаємо, що якщо значення більше, наприклад, 500, то це мм, інакше - см. 
                # Або якщо в назві поля є "мм" або "mm"
                # Тут простіше припустити, що вхідні дані в мм, якщо не вказано інше в назві метаполя
                # У вашому випадку немає явного розрізнення, тому будемо вважати, що дані в мм і ділимо на 10.
                # Якщо ваші дані вже в см, цю логіку треба змінити.
                return round(val_mm / 10, 2) if val_mm > 0 else "" # Переводимо мм в см, округлюємо
            except ValueError: return ""
        return ""

    def process_file(self, shopify_csv_path, prom_output_path, gemini_api_key):
        self._log(f"Початок обробки файлу: {shopify_csv_path}")
        self._log(f"Файл результату буде збережено в: {prom_output_path}")
        
        self._setup_gemini(gemini_api_key)

        try:
            shopify_df = pd.read_csv(shopify_csv_path, dtype=str) # Читаємо все як рядки для гнучкості
            self._log(f"Завантажено {len(shopify_df)} рядків з файлу Shopify.", "INFO")
        except FileNotFoundError:
            self._log(f"Помилка: Вхідний файл Shopify '{shopify_csv_path}' не знайдено.", "ERROR")
            return False
        except Exception as e:
            self._log(f"Помилка завантаження файлу Shopify '{shopify_csv_path}': {e}", "ERROR")
            return False

        prom_data_list_of_dicts = []
        processed_handles_agg = {} 
        product_unique_id_counter = self.PRODUCT_UNIQUE_ID_COUNTER_START
        group_id_counter = self.GROUP_ID_COUNTER_START

        total_rows_shopify = len(shopify_df)
        
        # Етап 1: Групування товарів за Handle та збір зображень
        self._log("Етап 1: Групування товарів та збір зображень...", "INFO")
        for index, shopify_row in shopify_df.iterrows():
            if self.progress_callback:
                self.progress_callback(index + 1, total_rows_shopify * 2) # *2 - приблизна оцінка двох етапів

            handle = shopify_row.get('Handle')
            if pd.isna(handle) or not str(handle).strip(): continue

            if handle not in processed_handles_agg:
                processed_handles_agg[handle] = {'main_row_data_list': [], 'images': set(), 'group_id': group_id_counter}
                group_id_counter += 1
            
            processed_handles_agg[handle]['main_row_data_list'].append(shopify_row.to_dict())
            img_src = shopify_row.get('Image Src')
            if pd.notna(img_src) and str(img_src).strip():
                processed_handles_agg[handle]['images'].add(str(img_src).strip())
        
        self._log(f"Знайдено {len(processed_handles_agg)} унікальних груп товарів (по Handle).", "INFO")

        # Етап 2: Обробка кожної групи товарів та їх варіантів
        self._log("Етап 2: Обробка груп товарів та генерація даних для Prom.ua...", "INFO")
        total_groups = len(processed_handles_agg)
        processed_groups_count = 0

        for handle_key, product_group_info in processed_handles_agg.items():
            processed_groups_count +=1
            if self.progress_callback:
                # Оновлюємо прогрес для другого етапу
                self.progress_callback(total_rows_shopify + processed_groups_count, total_rows_shopify + total_groups)
            
            self._log(f"Обробка групи: {handle_key} ({processed_groups_count}/{total_groups})", "DEBUG")

            current_prom_group_id = product_group_info['group_id']
            # Зберігаємо порядок зображень, як вони були в файлі, але унікальні
            all_images_for_handle_ordered = []
            seen_images_for_handle = set()
            for r_data in product_group_info['main_row_data_list']:
                 img_s = r_data.get('Image Src')
                 if pd.notna(img_s) and str(img_s).strip() and str(img_s).strip() not in seen_images_for_handle:
                     all_images_for_handle_ordered.append(str(img_s).strip())
                     seen_images_for_handle.add(str(img_s).strip())


            if not product_group_info['main_row_data_list']: continue
            
            # Знаходимо "головний" рядок для групи (для загальної інформації, як опис, теги)
            # Це може бути перший рядок, або рядок з найбільш повними даними
            first_valid_row_for_handle = product_group_info['main_row_data_list'][0] # Беремо перший як базовий

            for row_variant_data in product_group_info['main_row_data_list']:
                # Перевірка статусу та публікації (беремо з варіанту, якщо є, інакше з головного)
                is_published_str = str(row_variant_data.get('Published', first_valid_row_for_handle.get('Published', 'false'))).strip().lower()
                status_str = str(row_variant_data.get('Status', first_valid_row_for_handle.get('Status', 'draft'))).strip().lower()

                if not (is_published_str == 'true' and status_str == 'active'):
                    self._log(f"Пропуск варіанту (Handle: {handle_key}, SKU: {row_variant_data.get('Variant SKU', 'N/A')}), оскільки він не опублікований ('{is_published_str}') або не активний ('{status_str}').", "DEBUG")
                    continue
                
                sku = str(row_variant_data.get('Variant SKU', '')).strip()
                if not sku or sku.lower() == 'nan':
                    handle_str_for_sku_gen = str(first_valid_row_for_handle.get('Handle','')).strip().replace("-","_") # Заміна дефісів
                    sku = f"gen_sku_{handle_str_for_sku_gen}_{product_unique_id_counter}" if handle_str_for_sku_gen and handle_str_for_sku_gen.lower() != 'nan' else f"fb_sku_{product_unique_id_counter}"
                
                price_str = str(row_variant_data.get('Variant Price', '')).replace(',', '.')
                price = pd.to_numeric(price_str, errors='coerce')

                if pd.isna(price) or price == "":
                    self._log(f"Пропуск SKU {sku} (Handle: {handle_key}): відсутня або некоректна ціна варіанту ('{row_variant_data.get('Variant Price', '')}').", "WARNING")
                    continue

                # Кількість та доступність
                qty_str = str(row_variant_data.get('Variant Inventory Qty', ''))
                qty_num = pd.to_numeric(qty_str, errors='coerce')
                policy = str(row_variant_data.get('Variant Inventory Policy','deny')).lower()

                availability = self.DEFAULT_PROM_AVAILABILITY_IN_STOCK; quantity_val = ""
                if policy == 'deny':
                    if pd.notna(qty_num) and qty_num > 0: quantity_val = int(qty_num)
                    else: availability = self.DEFAULT_PROM_AVAILABILITY_OUT_OF_STOCK; quantity_val = 0
                elif policy == 'continue':
                     availability = self.DEFAULT_PROM_AVAILABILITY_IN_STOCK
                     quantity_val = "" # Prom розуміє це як "необмежено", якщо поле порожнє
                     if pd.notna(qty_num) and qty_num > 0: quantity_val = int(qty_num) # Якщо кількість є, показуємо
                else: # Якщо політика невідома, поводимося як deny
                    if pd.notna(qty_num) and qty_num > 0: quantity_val = int(qty_num)
                    else: availability = self.DEFAULT_PROM_AVAILABILITY_OUT_OF_STOCK; quantity_val = 0

                compare_price_str = str(row_variant_data.get('Variant Compare At Price', '')).replace(',', '.')
                compare_price = pd.to_numeric(compare_price_str, errors='coerce')
                price_val = price
                price_from_val = ""; discount_val = ""
                if pd.notna(compare_price) and compare_price > price:
                    price_from_val = compare_price
                    if compare_price > 0: discount_val = f"{round(((compare_price - price) / compare_price) * 100)}%"
                
                # --- Формування назви товару з варіантами ---
                base_title = str(first_valid_row_for_handle.get('Title', '')).strip()
                variant_title_parts = []
                for i in range(1, 4): # Shopify має до 3 опцій
                    option_name = str(row_variant_data.get(f'Option{i} Name', '')).strip()
                    option_value = str(row_variant_data.get(f'Option{i} Value', '')).strip()
                    if option_name and option_value and option_name.lower() != 'title': # 'Title' - це зазвичай основна назва
                        # Додаємо значення опції, якщо воно ще не міститься в базовій назві
                        if option_value.lower() not in base_title.lower():
                             variant_title_parts.append(option_value)
                
                final_title = base_title
                if variant_title_parts:
                    final_title += " (" + ", ".join(variant_title_parts) + ")"
                final_title = final_title[:255] # Обмеження Prom на довжину назви

                body_html = str(first_valid_row_for_handle.get('Body (HTML)', ''))
                seo_title = str(first_valid_row_for_handle.get('SEO Title', '')).strip() or final_title
                seo_desc_raw = str(first_valid_row_for_handle.get('SEO Description', ''))
                tags = str(first_valid_row_for_handle.get('Tags', ''))
                vendor = str(first_valid_row_for_handle.get('Vendor', ''))
                
                prom_main_desc_ukr = self.generate_description_with_gemini(body_html, final_title, self.PROM_DESCRIPTION_LIMIT_MAIN)
                html_desc_ukr = self.smart_truncate(self.clean_html_basic(seo_desc_raw if pd.notna(seo_desc_raw) and seo_desc_raw else body_html), self.PROM_SEO_DESCRIPTION_LIMIT)

                item_data = {
                    "Код_товара": sku, "Название_позиции": final_title, 
                    "Поисковые_запросы": tags, "Описание": prom_main_desc_ukr, 
                    "Тип_товара": self.DEFAULT_PROM_PRODUCT_TYPE, "Цена": price_val, 
                    "Цена от": price_from_val, "Ярлык": "", 
                    "HTML_заголовок": seo_title[:255], "HTML_описание": html_desc_ukr, 
                    "HTML_ключевые_слова": tags, "Валюта": self.DEFAULT_PROM_CURRENCY,
                    "Скидка": discount_val, "Cрок действия скидки от": "", "Cрок действия скидки до": "",
                    "Единица_измерения": self.DEFAULT_PROM_UNIT,
                    "Минимальный_объем_заказа": "", "Оптовая_цена": "", "Минимальный_заказ_опт": "",
                    "Ссылка_изображения": ",".join(filter(None, all_images_for_handle_ordered)),
                    "Наличие": availability, "Количество": quantity_val,
                    "Производитель": vendor, "Страна_производитель": self.DEFAULT_PROM_COUNTRY_MANUFACTURER,
                    "Номер_группы": self.DEFAULT_PROM_CATEGORY_ID, # Може бути змінено пізніше
                    "Адрес_подраздела": self.DEFAULT_PROM_CATEGORY_URL, # Може бути змінено пізніше
                    "Возможность_поставки": "", "Срок_поставки": "", "Способ_упаковки": "",
                    "Личные_заметки": "", "Продукт_на_сайте": "1", 
                    "Идентификатор_товара": sku, 
                    "Уникальный_идентификатор": product_unique_id_counter, 
                    "Идентификатор_подраздела": "", "Идентификатор_группы": self.DEFAULT_PROM_CATEGORY_ID, # Може бути змінено
                    "Подарки": "", "Сопутствующие": "",
                    "ID_группы_разновидностей": current_prom_group_id,
                }
                product_unique_id_counter += 1

                gtin = str(row_variant_data.get('Variant Barcode', '')).strip()
                item_data["Код_маркування_(GTIN)"] = "" if gtin.lower() == 'nan' else gtin
                
                mpn_google = str(row_variant_data.get('Google Shopping / MPN', '')).strip() # З варіанту
                if not mpn_google or mpn_google.lower() == 'nan': # Якщо немає, то з головного товару
                    mpn_google = str(first_valid_row_for_handle.get('Google Shopping / MPN', '')).strip()

                mpn_val = mpn_google if mpn_google and mpn_google.lower() != 'nan' else \
                          (sku if sku and sku.lower() != 'nan' and not sku.startswith("gen_sku_") and not sku.startswith("fb_sku_") else "")
                item_data["Номер_пристрою_(MPN)"] = mpn_val

                weight_g_variant = pd.to_numeric(str(row_variant_data.get('Variant Grams','')).replace(',','.'), errors='coerce')
                weight_g_main = pd.to_numeric(str(first_valid_row_for_handle.get('Variant Grams','')).replace(',','.'), errors='coerce')
                final_weight_g = weight_g_variant if pd.notna(weight_g_variant) else weight_g_main
                item_data["Вага,кг"] = round(final_weight_g / 1000, 3) if pd.notna(final_weight_g) and final_weight_g > 0 else ""

                item_data["Ширина,см"] = self.parse_dim_to_cm(first_valid_row_for_handle.get('Ширина (product.metafields.custom.szeroko_)', ""))
                item_data["Висота,см"] = self.parse_dim_to_cm(first_valid_row_for_handle.get('Висота (product.metafields.custom.wysoko_)', ""))
                item_data["Довжина,см"] = self.parse_dim_to_cm(first_valid_row_for_handle.get('Глибина (product.metafields.custom.glebokosc)', ""))
                
                char_block_num_temp = 1
                for char_map_entry in self.CHARACTERISTIC_MAPPING:
                    if char_block_num_temp > self.MAX_CHARACTERISTIC_BLOCKS_PROM: break
                    meta_val_raw = first_valid_row_for_handle.get(char_map_entry['shopify_metafield'])
                    if pd.notna(meta_val_raw) and str(meta_val_raw).strip():
                        meta_val_clean = str(meta_val_raw).strip()
                        if char_map_entry['shopify_metafield'] == 'Теплова потужність (product.metafields.custom.moc_grzewna)':
                            meta_val_clean = re.sub(r'[^\d.]', '', meta_val_clean.upper().replace('W', '')).strip()
                        elif char_map_entry['shopify_metafield'] == 'Можливість прихованого монтажу (product.metafields.custom.mo_liwo_ukrytego_montowania)':
                             meta_val_clean = "Так" if meta_val_clean.lower() in ['true', '1', 'yes', 'tak', 'є'] else "Ні"
                        
                        item_data[f"{self.CHAR_NAME_HEADER}_{char_block_num_temp}"] = char_map_entry['prom_name']
                        item_data[f"{self.CHAR_UNIT_HEADER}_{char_block_num_temp}"] = char_map_entry['unit']
                        item_data[f"{self.CHAR_VALUE_HEADER}_{char_block_num_temp}"] = meta_val_clean
                        char_block_num_temp += 1
                prom_data_list_of_dicts.append(item_data)

        if not prom_data_list_of_dicts:
            self._log("Не знайдено активних товарів для експорту після всіх фільтрів.", "WARNING")
            return False
        
        # --- СТВОРЕННЯ ТА ЗАПИС ВИХІДНОГО ФАЙЛУ ---
        self._log(f"Етап 3: Запис {len(prom_data_list_of_dicts)} товарів у файл {prom_output_path}...", "INFO")
        try:
            with open(prom_output_path, 'w', newline='', encoding='utf-8-sig') as csvfile:
                csv_writer = csv.writer(csvfile, delimiter=';')
                csv_writer.writerow(self.prom_headers_official)
                
                for item_dict in prom_data_list_of_dicts:
                    row_to_write = []
                    for header in self.prom_headers_official:
                        # Для звичайних заголовків та для заголовків характеристик з індексами (_1, _2, ...)
                        # Якщо header це базове ім'я характеристики (без індексу), ми його пропускаємо,
                        # бо дані для характеристик вже мають індекси в item_dict.
                        # Однак, prom_headers_official вже містить заголовки з повтореннями для блоків.
                        # Тому просто беремо значення з item_dict за ключем header.
                        # Якщо такого ключа немає (наприклад, для порожніх блоків характеристик, які не були заповнені),
                        # то get поверне порожній рядок.
                        
                        # Коректний підхід: ітерувати по prom_headers_official і для кожного заголовка
                        # шукати відповідне значення в item_dict.
                        # Для характеристик, item_dict має ключі з індексами (Название_Характеристики_1, ...).
                        # А prom_headers_official має просто "Название_Характеристики" багато разів.
                        # Це не спрацює напряму.
                        
                        # Потрібно формувати рядок, базуючись на структурі prom_headers_official
                        # та даних з item_dict, які мають індексовані ключі для характеристик.
                        pass # Логіку формування рядка перенесемо нижче

                    # Формуємо рядок на основі item_dict та порядку в self.prom_headers_official
                    current_char_idx = 1
                    for official_header in self.prom_headers_official:
                        if official_header == self.CHAR_NAME_HEADER:
                            row_to_write.append(item_dict.get(f"{self.CHAR_NAME_HEADER}_{current_char_idx}", ""))
                        elif official_header == self.CHAR_UNIT_HEADER:
                            row_to_write.append(item_dict.get(f"{self.CHAR_UNIT_HEADER}_{current_char_idx}", ""))
                        elif official_header == self.CHAR_VALUE_HEADER:
                            row_to_write.append(item_dict.get(f"{self.CHAR_VALUE_HEADER}_{current_char_idx}", ""))
                            current_char_idx += 1 # Переходимо до наступного блоку характеристик
                        else:
                            # Це звичайний заголовок
                            row_to_write.append(item_dict.get(official_header, ""))
                    csv_writer.writerow(row_to_write)

            self._log(f"Файл '{prom_output_path}' успішно створено. Оброблено {len(prom_data_list_of_dicts)} товарів/варіантів.", "SUCCESS")
            if self.progress_callback: self.progress_callback(1, 1, final=True) # Завершення прогресу
            return True
        except PermissionError:
            self._log(f"Помилка збереження '{prom_output_path}': Відмовлено в доступі. Можливо, файл відкритий в іншій програмі.", "ERROR")
            return False
        except Exception as e: 
            self._log(f"Помилка збереження '{prom_output_path}': {e}", "ERROR")
            import traceback
            self._log(traceback.format_exc(), "ERROR")
            return False

# --- Клас GUI ---
class ConverterApp:
    def __init__(self, root_window):
        self.root = root_window
        self.root.title("Shopify CSV -> Prom.ua CSV Конвертер v1.1")
        self.root.geometry("850x700")

        self.style = ttk.Style()
        try:
            # Спробуємо кілька тем для кращого вигляду на різних ОС
            available_themes = self.style.theme_names()
            if 'clam' in available_themes: self.style.theme_use('clam')
            elif 'vista' in available_themes and os.name == 'nt': self.style.theme_use('vista') # Для Windows
            elif 'aqua' in available_themes and sys.platform == 'darwin': self.style.theme_use('aqua') # Для macOS
            # 'alt', 'default', 'classic' - запасні варіанти
        except tk.TclError:
            self._log_message_gui("Тема ttk не змогла бути встановлена, використовується стандартна.", "WARNING", internal=True)


        self.shopify_csv_path = tk.StringVar()
        self.prom_output_path = tk.StringVar()
        self.gemini_api_key = tk.StringVar()

        self.log_queue = queue.Queue()
        self.converter = ShopifyToPromConverter(logger_func=self.log_message_from_thread, progress_callback=self.update_progress)

        self._setup_gui_elements()
        self._check_log_queue()
        self._log_message_gui("Ласкаво просимо! Налаштуйте шляхи та запустіть обробку.", "INFO", internal=True)


    def _log_message_gui(self, message, level="INFO", internal=False):
        if not internal and hasattr(self, 'log_text_area'):
            self.log_text_area.config(state='normal')
            timestamp = time.strftime("%H:%M:%S")
            formatted_message = f"[{timestamp}] [{level}]: {message}\n"
            
            tag_name = level.lower()
            self.log_text_area.tag_configure(tag_name, foreground=self._get_log_color(level))
            
            self.log_text_area.insert(tk.END, formatted_message, tag_name)
            self.log_text_area.see(tk.END)
            self.log_text_area.config(state='disabled')
        elif internal: # Для логів самого GUI до створення log_text_area
            print(f"[{level}]: {message}")


    def _get_log_color(self, level):
        if level == "ERROR": return "red"
        if level == "WARNING": return "orange"
        if level == "SUCCESS": return "green"
        if level == "DEBUG": return "grey"
        return "black"

    def _setup_gui_elements(self):
        # --- Головний фрейм ---
        main_frame = ttk.Frame(self.root, padding="15")
        main_frame.pack(fill=tk.BOTH, expand=True)
        main_frame.columnconfigure(0, weight=1) # Дозволяємо секціям розширюватись

        # --- Секція 1: Вхідні дані ---
        input_data_frame = ttk.LabelFrame(main_frame, text="1. Вхідні Дані та Налаштування API", padding="10")
        input_data_frame.grid(row=0, column=0, padx=5, pady=(0,10), sticky="ew")
        input_data_frame.columnconfigure(1, weight=1) # Дозволяє полю вводу розширюватися

        ttk.Label(input_data_frame, text="Shopify CSV файл:").grid(row=0, column=0, padx=5, pady=5, sticky="w")
        self.shopify_path_entry = ttk.Entry(input_data_frame, textvariable=self.shopify_csv_path, width=70)
        self.shopify_path_entry.grid(row=0, column=1, padx=5, pady=5, sticky="ew")
        ttk.Button(input_data_frame, text="Вибрати...", command=self._select_shopify_file).grid(row=0, column=2, padx=5, pady=5)

        ttk.Label(input_data_frame, text="Gemini API Key:").grid(row=1, column=0, padx=5, pady=5, sticky="w")
        self.gemini_key_entry = ttk.Entry(input_data_frame, textvariable=self.gemini_api_key, width=70, show="*")
        self.gemini_key_entry.grid(row=1, column=1, padx=5, pady=5, sticky="ew")
        self.show_api_key_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(input_data_frame, text="Показати", variable=self.show_api_key_var, command=self._toggle_api_key_visibility).grid(row=1, column=2, padx=5, pady=5, sticky="w")

        # --- Секція 2: Вихідний файл ---
        output_file_frame = ttk.LabelFrame(main_frame, text="2. Вихідний Файл для Prom.ua", padding="10")
        output_file_frame.grid(row=1, column=0, padx=5, pady=(0,10), sticky="ew")
        output_file_frame.columnconfigure(1, weight=1)

        ttk.Label(output_file_frame, text="Зберегти як:").grid(row=0, column=0, padx=5, pady=5, sticky="w")
        self.prom_output_entry = ttk.Entry(output_file_frame, textvariable=self.prom_output_path, width=70)
        self.prom_output_entry.grid(row=0, column=1, padx=5, pady=5, sticky="ew")
        ttk.Button(output_file_frame, text="Вибрати місце...", command=self._select_output_file).grid(row=0, column=2, padx=5, pady=5)

        # --- Секція 3: Керування та Прогрес ---
        control_frame = ttk.Frame(main_frame, padding="5") # Без LabelFrame
        control_frame.grid(row=2, column=0, padx=5, pady=(5,10), sticky="ew")
        control_frame.columnconfigure(0, weight=1) # Прогрес-бар займає вільне місце
        control_frame.columnconfigure(1, weight=0) # Кнопка не розтягується

        self.progress_bar = ttk.Progressbar(control_frame, orient="horizontal", length=400, mode="determinate")
        self.progress_bar.grid(row=0, column=0, padx=(0,10), pady=5, sticky="ew")

        self.process_button = ttk.Button(control_frame, text="🚀 Запустити Обробку", command=self._start_processing_thread, style="Accent.TButton")
        self.process_button.grid(row=0, column=1, padx=5, pady=5, sticky="e")
        self.style.configure("Accent.TButton", font=('Helvetica', 10, 'bold'), foreground="white", background="#0078D7") # Приклад стилізації кнопки


        # --- Секція 4: Логи ---
        log_frame = ttk.LabelFrame(main_frame, text="4. Логи Обробки", padding="10")
        log_frame.grid(row=3, column=0, padx=5, pady=0, sticky="nsew") # Розтягуємо цю секцію
        main_frame.rowconfigure(3, weight=1) # Дозволяємо секції логів розширюватися по вертикалі
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)


        self.log_text_area = tk.Text(log_frame, height=15, width=80, state='disabled', wrap=tk.WORD, relief=tk.SUNKEN, borderwidth=1, font=("Consolas", 9) if os.name == 'nt' else ("Monaco", 10))
        
        log_scrollbar_y = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text_area.yview)
        self.log_text_area.config(yscrollcommand=log_scrollbar_y.set)
        log_scrollbar_y.grid(row=0, column=1, sticky="ns")
        
        log_scrollbar_x = ttk.Scrollbar(log_frame, orient=tk.HORIZONTAL, command=self.log_text_area.xview)
        self.log_text_area.config(xscrollcommand=log_scrollbar_x.set, padx=5, pady=5) # Додаємо внутрішні відступи
        log_scrollbar_x.grid(row=1, column=0, sticky="ew")

        self.log_text_area.grid(row=0, column=0, sticky="nsew")

    def _toggle_api_key_visibility(self):
        self.gemini_key_entry.config(show="" if self.show_api_key_var.get() else "*")

    def _select_shopify_file(self):
        filepath = filedialog.askopenfilename(
            title="Виберіть Shopify CSV файл",
            filetypes=(("CSV files", "*.csv"), ("All files", "*.*"))
        )
        if filepath:
            self.shopify_csv_path.set(filepath)
            self._log_message_gui(f"Вибрано вхідний файл: {filepath}")

    def _select_output_file(self):
        filepath = filedialog.asksaveasfilename(
            title="Зберегти Prom.ua CSV як...",
            defaultextension=".csv",
            initialfile="prom_import_converted.csv",
            filetypes=(("CSV files", "*.csv"), ("All files", "*.*"))
        )
        if filepath:
            self.prom_output_path.set(filepath)
            self._log_message_gui(f"Файл результату буде збережено як: {filepath}")

    def log_message_from_thread(self, message, level="INFO"):
        self.log_queue.put((message, level))

    def _check_log_queue(self):
        try:
            while True:
                message, level = self.log_queue.get_nowait()
                self._log_message_gui(message, level)
                # self.root.update_idletasks() # Може викликати затримки, якщо повідомлень багато
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self._check_log_queue)

    def update_progress(self, current_step, total_steps, final=False):
        if total_steps > 0:
            percentage = (current_step / total_steps) * 100
            if final: percentage = 100 # Гарантовано 100% в кінці
            self.root.after(0, lambda p=percentage: self.progress_bar.config(value=p))
            # self.root.after(0, self.root.update_idletasks) # Оновлення може бути ресурсомістким

    def _start_processing_thread(self):
        shopify_file = self.shopify_csv_path.get()
        prom_file = self.prom_output_path.get()
        api_key = self.gemini_api_key.get()

        if not shopify_file or not os.path.exists(shopify_file):
            messagebox.showerror("Помилка Входу", "Будь ласка, виберіть коректний вхідний Shopify CSV файл.")
            return
        if not prom_file:
            messagebox.showerror("Помилка Виходу", "Будь ласка, вкажіть шлях для збереження вихідного файлу Prom.ua.")
            return
        
        output_dir = os.path.dirname(prom_file)
        if output_dir and not os.path.exists(output_dir):
            try:
                os.makedirs(output_dir, exist_ok=True) # exist_ok=True для безпеки
                self._log_message_gui(f"Створено директорію: {output_dir}", "INFO")
            except Exception as e:
                messagebox.showerror("Помилка Директорії", f"Не вдалося створити директорію: {output_dir}\n{e}")
                return

        self._log_message_gui("Запуск обробки...", "INFO")
        self.process_button.config(state=tk.DISABLED)
        self.progress_bar['value'] = 0

        threading.Thread(
            target=self._run_conversion, 
            args=(shopify_file, prom_file, api_key),
            daemon=True
        ).start()

    def _run_conversion(self, shopify_file, prom_file, api_key):
        try:
            start_time = time.time()
            success = self.converter.process_file(shopify_file, prom_file, api_key)
            duration = time.time() - start_time
            
            if success:
                msg = f"Обробку успішно завершено за {duration:.2f} сек."
                self.log_message_from_thread(msg, "SUCCESS")
                self.root.after(0, lambda: messagebox.showinfo("Успіх!", msg))
            else:
                msg = "Обробка завершилася з помилками. Дивіться деталі у логах."
                self.log_message_from_thread(msg, "ERROR")
                self.root.after(0, lambda: messagebox.showerror("Помилка", msg))
        except Exception as e:
            err_msg = f"Критична помилка під час обробки: {e}"
            self.log_message_from_thread(err_msg, "ERROR")
            import traceback
            self.log_message_from_thread(traceback.format_exc(), "ERROR")
            self.root.after(0, lambda em=err_msg: messagebox.showerror("Критична Помилка", em))
        finally:
            self.root.after(0, lambda: self.process_button.config(state=tk.NORMAL))


if __name__ == "__main__":
    root = tk.Tk()
    app = ConverterApp(root)
    root.mainloop()