from django.http import JsonResponse
from .models import Equipment, EquipmentImage, Seller
from django.utils import timezone
import datetime
import re
from difflib import SequenceMatcher
import os
from django.conf import settings
from django.template.loader import render_to_string
from django.core.mail import send_mail

CHAT_FLOW = [
    'name', 'brand', 'model', 'condition', 'description',
    'rent_or_sell', 'rent_price', 'purchase_price', 'purchase_date',
    'ownership_proof', 'equipment_images', 'confirmation'
]

class NLPProcessor:
    """Enhanced NLP processing for the chatbot"""
    @staticmethod
    def similarity_ratio(a, b):
        """Calculate similarity between two strings"""
        return SequenceMatcher(None, a.lower(), b.lower()).ratio()

    @staticmethod
    def extract_intent_and_confidence(message):
        """Extract intent with confidence scoring"""
        message = message.lower().strip()
        intent_patterns = {
            'add_equipment': [
                (r'(can i|how do i|want to|need to|i want|i need).*(add|register|upload|list|submit).*(equipment|machine|machinery)', 0.95),
                (r'(add|register|upload|list|submit).*(equipment|machine|machinery)', 0.9),
                (r'(sell|rent).*(equipment|machine|machinery)', 0.85),
                (r'(equipment|machine|machinery).*(add|register|upload|list|submit)', 0.9),
                (r'(can i|how do i|want to|need to).*(equipment|machine|machinery)', 0.8),
                (r'(new|my).*(equipment|machine|machinery)', 0.7),
                (r'(construction|heavy|industrial).*(equipment|machinery)', 0.75),
            ],
            'delete_equipment': [ # New intent for deletion
                (r'(delete|remove|take down|del).*(equipment|machine|listing|item)', 0.95),
                (r'(i want to|want to|need to).*(delete|remove).*(equipment|machine)', 0.9),
                (r'delete my (equipment|machine)', 0.85),
            ],
            'edit_equipment': [ # New intent for editing
                (r'(edit|update|change|modify).*(equipment|machine|listing|item)', 0.95),
                (r'(i want to|want to|need to).*(edit|update|change|modify).*(equipment|machine)', 0.9),
                (r'edit my (equipment|machine)', 0.85),
            ],
            'seller_query': [ # Q&A intent for seller/equipment data
                (r'^(how many|count|number of)\b.*', 0.9),
                (r'\b(list|show|display)\b.*(my|me|equipment|approved|pending|rent|sell|purchase)', 0.9),
                (r'\b(do i have|what are my|show my)\b.*(equipment|approved|pending)', 0.85),
                (r'\b(details|info|information)\b.*(equipment|code|eq\d{4})', 0.85),
            ],
            'acknowledgement': [ # thanks/ok/fine/affirmations (lightweight)
                (r'^(thank you|thanks|thx|ty|ok|okay|okk+|oky|okie|k|kk|kkk|fine|great|awesome|cool|nice|got it|noted|alright|sure|perfect|sounds good|sgtm|👍|🙏|🙂|👌|haan|haan ji|ha|ji|theek hai|thik hai|thik h|achha|acha)$', 0.95),
                (r'\b(thank you|thanks|thx|ty|ok|okay|okk+|oky|okie|k|kk|kkk|fine|great|awesome|cool|nice|got it|noted|alright|sure|perfect|sounds good|sgtm|haan|haan ji|ha|ji|theek hai|thik hai|thik h|achha|acha)\b|👍|🙏|🙂|👌', 0.85),
            ],
            'cancel': [
                (r'^(cancel|stop|quit|exit|end|abort)$', 0.95),
                (r'(i want to|want to|let me).*(cancel|stop|quit|exit)', 0.9),
                (r'(don\'t want|not want).*(continue|proceed)', 0.85),
            ],
            'resume': [
                (r'^(resume|continue|proceed)$', 0.95),
                (r'(want to|let me).*(resume|continue)', 0.9),
            ],
            'restart': [
                (r'^(restart|start over|begin again)$', 0.95),
                (r'(want to|let me).*(restart|start over)', 0.9),
            ],
            'done': [
                (r'^(done|finished|complete|finish|next)$', 0.95),
                (r'(i am|i\'m).*(done|finished)', 0.9),
                (r'(that\'s all|all done|upload complete)', 0.85),
            ],
            'more': [
                (r'^(more|add more|upload more|additional)', 0.95),
                (r'(want to|need to).*(add more|upload more)', 0.9),
                (r'(more images|more photos|additional images)', 0.85),
                (r'(upload|add).*(more|additional)', 0.8),
            ],
            'help': [
                (r'^(help|what|how)$', 0.95),
                (r'(what can you|what do you|how do you)', 0.9),
                (r'(i don\'t understand|confused|explain)', 0.85),
            ]
        }
        max_confidence = 0
        detected_intent = None
        for intent, patterns in intent_patterns.items():
            for pattern, confidence in patterns:
                if re.search(pattern, message):
                    if confidence > max_confidence:
                        max_confidence = confidence
                        detected_intent = intent
        return detected_intent, max_confidence

    @staticmethod
    def extract_equipment_details(message):
        """Extract equipment name, brand, model from natural language"""
        message = message.lower()
        brands = ['caterpillar', 'cat', 'jcb', 'komatsu', 'volvo', 'hitachi', 'liebherr', 'terex', 'case', 'john deere', 'bobcat']
        equipment_types = ['excavator', 'bulldozer', 'crane', 'loader', 'mixer', 'dumper', 'roller', 'grader']
        extracted = {}
        for brand in brands:
            if brand in message:
                extracted['brand'] = brand.upper() if brand == 'cat' else brand.title()
                break
        for eq_type in equipment_types:
            if eq_type in message:
                extracted['type'] = eq_type.title()
                break
        model_match = re.search(r'\b([a-z]*\d+[a-z]*)\b', message)
        if model_match:
            extracted['model'] = model_match.group(1).upper()
        return extracted

    @staticmethod
    def normalize_condition(message):
        """Normalize condition input to standard values"""
        message = message.lower().strip()
        condition_mapping = {
            'new': ['new', 'brand new', 'unused', 'fresh', 'latest'],
            'used': ['used', 'old', 'worn', 'second hand', 'pre owned', 'fair', 'needs work', 'poor']
        }
        for standard, variations in condition_mapping.items():
            for variation in variations:
                if variation in message:
                    return standard.capitalize()
        for standard, variations in condition_mapping.items():
            for variation in variations:
                if NLPProcessor.similarity_ratio(message, variation) > 0.8:
                    return standard.capitalize()
        return None

    @staticmethod
    def extract_price(message):
        """Extract price from natural language"""
        message = message.lower().replace(',', '').replace('₹', '').replace('rs', '').replace('rupees', '')
        number_words = {
            'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5,
            'thousand': 1000, 'lakh': 100000, 'lakhs': 100000,
            'k': 1000, '1k': 1000, '2k': 2000, '5k': 5000, '10k': 10000
        }
        for word, value in number_words.items():
            if word in message:
                message = message.replace(word, str(value))
        price_match = re.search(r'(\d+(?:\.\d+)?)', message)
        if price_match:
            return float(price_match.group(1))
        return None

    @staticmethod
    def extract_date(message):
        """Extract and normalize date from various formats"""
        message = message.strip()
        date_formats = [
            '%d-%m-%Y', '%d/%m/%Y', '%d.%m.%Y',
            '%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d',
            '%d-%m-%y', '%d/%m/%y', '%d.%m.%y'
        ]
        for fmt in date_formats:
            try:
                parsed_date = datetime.datetime.strptime(message, fmt).date()
                return parsed_date.isoformat()
            except ValueError:
                continue
        if 'yesterday' in message.lower():
            return (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        elif 'today' in message.lower():
            return datetime.date.today().isoformat()
        elif 'last month' in message.lower():
            last_month = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
            return last_month.isoformat()
        return None

    @staticmethod
    def parse_rent_sell_preference(message):
        """Parse rent/sell preference from natural language"""
        message = message.lower()
        rent_keywords = ['rent', 'rental', 'lease', 'hire', 'rent out', 'for rent']
        sell_keywords = ['sell', 'sale', 'purchase', 'buy', 'for sale']
        is_for_rent = any(keyword in message for keyword in rent_keywords)
        is_for_purchase = any(keyword in message for keyword in sell_keywords)
        if is_for_rent and not is_for_purchase:
            return True, False
        elif is_for_purchase and not is_for_rent:
            return False, True
        else:
            return None, None

def process_chatbot_message(request, message):
    if 'chat_state' not in request.session:
        request.session['chat_state'] = 'start'
        request.session['equipment_data'] = {}
    state = request.session['chat_state']
    data = request.session['equipment_data']
    original_message = message.strip()
    message = message.strip().lower()
    intent, confidence = NLPProcessor.extract_intent_and_confidence(original_message)

    if message == 'check_session':
        if state != 'start' and state != 'ask_name':
            return JsonResponse({'response': '', 'has_ongoing_session': True})
        return JsonResponse({'response': '', 'has_ongoing_session': False})

    if message == 'check_ongoing':
        has_ongoing = state not in ['start', 'ask_name']
        return JsonResponse({'has_ongoing_process': has_ongoing})

    if intent == 'cancel' and confidence > 0.8 or message == 'cancel_process':
        return handle_cancel(request)

    if intent == 'resume' and confidence > 0.8:
        if state != 'start' and state != 'ask_name':
            return get_resume_message(state, data)
        return JsonResponse({'response': 'No process to resume. Say "add equipment" to start a new registration.'})

    if intent == 'restart' and confidence > 0.8:
        # Clean up any uploaded temp files before restarting
        try:
            cleanup_temp_uploads(request.session.get('equipment_data', {}))
        except Exception:
            pass
        request.session['chat_state'] = 'start'
        request.session['equipment_data'] = {}
        return JsonResponse({'response': 'Process restarted. Say "add equipment", "register machine", or "upload equipment" to begin.'})

    # Handle delete equipment intent
    if intent == 'delete_equipment' and confidence > 0.8:
        request.session['chat_state'] = 'display_seller_equipment' # New state to display equipment
        request.session['equipment_data'] = {} # Clear any ongoing registration
        return display_seller_equipment(request) # Call new function to display equipment

    # Handle edit equipment intent
    if intent == 'edit_equipment' and confidence > 0.8:
        request.session['chat_state'] = 'display_seller_equipment_edit'
        request.session['equipment_data'] = {}
        return display_seller_equipment_for_edit(request)

    # Handle seller database Q&A
    if intent == 'seller_query' and confidence > 0.75:
        return answer_seller_database_question(request, original_message)

    # Handle lightweight acknowledgements without changing state
    if intent == 'acknowledgement' and confidence > 0.75:
        return contextual_acknowledgement(request)

    if state == 'start':
        if intent == 'add_equipment' and confidence > 0.7:
            request.session['chat_state'] = 'ask_name'
            return JsonResponse({
                'response': (
                    'Great! I can help you register your equipment. You have two options:\n'
                    '📝 Quick Form: Go to Dashboard → Add Equipment\n'
                    '💬 Chat with me: I\'ll guide you step by step\n\n'
                    'Shall we begin the chat process? (Type "yes" or "start")\n'
                    '(You can type "cancel" anytime to stop)'
                )
            })
        elif intent == 'add_equipment' and confidence > 0.4:
            return JsonResponse({'response': 'It sounds like you want to add equipment! Try saying "add equipment", "register machine", or "upload equipment" to get started.'})
        elif intent == 'help':
            return JsonResponse({'response': 'I can help you register construction equipment for rent or sale. Just say:\n• "add equipment"\n• "register machine"\n• "upload equipment"\n• "delete equipment"\n\nWhat would you like to do?'})
        else:
            return JsonResponse({'response': 'I\'m here to help you register equipment for rent or sale. Try saying:\n• "add equipment"\n• "register my machine"\n• "I want to upload equipment"\n• "delete equipment"'})

    if state == 'ask_name':
        if message in ['yes', 'y', 'ok', 'sure', 'start', 'begin', 'proceed']:
            request.session['chat_state'] = 'name'
            return JsonResponse({'response': '🏗️ What is the Equipment Name?\n(e.g., "JCB Excavator", "Concrete Mixer", "Hydraulic Crane")\n\n(Type "cancel" to stop)'})
        elif intent == 'cancel':
            # Clean up any uploaded temp files
            try:
                cleanup_temp_uploads(request.session.get('equipment_data', {}))
            except Exception:
                pass
            request.session['chat_state'] = 'start'
            request.session['equipment_data'] = {}
            return JsonResponse({'response': 'No problem! Come back when you\'re ready to register your equipment.'})
        else:
            return JsonResponse({'response': 'Would you like to start the equipment registration process? Please type "yes" to continue or "cancel" to stop.'})

    elif state == 'name':
        extracted_details = NLPProcessor.extract_equipment_details(original_message)
        data['name'] = original_message
        if 'brand' in extracted_details:
            data['suggested_brand'] = extracted_details['brand']
        if 'model' in extracted_details:
            data['suggested_model'] = extracted_details['model']
        request.session['chat_state'] = 'brand'
        response = f'✅ Equipment Name: {original_message}\n\n🏭 What\'s the Brand/Manufacturer?'
        if 'suggested_brand' in data:
            response += f'\n(I detected "{data["suggested_brand"]}" - just type "yes" to confirm or enter a different brand)'
        response += '\n\n(Type "cancel" to stop)'
        return JsonResponse({'response': response})

    elif state == 'brand':
        if message in ['yes', 'y', 'correct', 'right'] and 'suggested_brand' in data:
            data['brand'] = data['suggested_brand']
            del data['suggested_brand']
        else:
            data['brand'] = original_message
        request.session['chat_state'] = 'model'
        response = f'✅ Brand: {data["brand"]}\n\n🔧 What\'s the Model?'
        if 'suggested_model' in data:
            response += f'\n(I detected "{data["suggested_model"]}" - type "yes" to confirm or enter a different model)'
        response += '\n\n(Type "cancel" to stop)'
        return JsonResponse({'response': response})

    elif state == 'model':
        if message in ['yes', 'y', 'correct', 'right'] and 'suggested_model' in data:
            data['model'] = data['suggested_model']
            del data['suggested_model']
        else:
            data['model'] = original_message
        request.session['chat_state'] = 'condition'
        return JsonResponse({'response': f'✅ Model: {data["model"]}\n\n⚙️ What\'s the Condition?\n• New (brand new, unused)\n• Used (shows wear, may need some work)\n\n(Type "cancel" to stop)'})

    elif state == 'condition':
        normalized_condition = NLPProcessor.normalize_condition(original_message)
        if normalized_condition in ['New', 'Used']:
            data['condition'] = normalized_condition
            request.session['chat_state'] = 'description'
            return JsonResponse({'response': f'✅ Condition: {normalized_condition}\n\n📝 Please add a Description:\n(Describe the equipment, its features, usage, etc.)\n\n(Type "cancel" to stop)'})
        else:
            return JsonResponse({'response': 'Please specify the condition as:\n• "New" - brand new, unused\n• "Used" - shows wear, may need work\n\n(Type "cancel" to stop)'})

    elif state == 'description':
        data['description'] = original_message
        request.session['chat_state'] = 'rent_or_sell'
        return JsonResponse({'response': f'✅ Description added\n\n💰 Is this equipment for:\n• "Rent" - available for rental\n• "Sell" - available for purchase\n\n(Type "cancel" to stop)'})

    elif state == 'rent_or_sell':
        is_for_rent, is_for_purchase = NLPProcessor.parse_rent_sell_preference(original_message)
        if is_for_rent is not None and is_for_purchase is not None:
            data['is_for_rent'] = is_for_rent
            data['is_for_purchase'] = is_for_purchase
            if is_for_rent:
                request.session['chat_state'] = 'rent_price'
                return JsonResponse({'response': '✅ Availability updated\n\n💵 What\'s the Rent Price Per Day?\n(e.g., "5000", "₹5000", "five thousand")\n\n(Type "cancel" to stop)'})
            elif is_for_purchase:
                request.session['chat_state'] = 'purchase_price'
                return JsonResponse({'response': '✅ Availability updated\n\n💰 What\'s the Purchase Price?\n(e.g., "500000", "₹5 lakh", "five lakh")\n\n(Type "cancel" to stop)'})
        else:
            return JsonResponse({'response': 'Please specify:\n• "Rent" - for rental only\n• "Sell" - for sale only\n\n(Type "cancel" to stop)'})

    elif state == 'rent_price':
        price = NLPProcessor.extract_price(original_message)
        if price is not None and price > 0:
            data['rent_price_per_day'] = price
            if data.get('is_for_purchase'):
                request.session['chat_state'] = 'purchase_price'
                return JsonResponse({'response': f'✅ Rent Price: ₹{price}/day\n\n💰 What\'s the Purchase Price?\n(e.g., "500000", "₹5 lakh")\n\n(Type "cancel" to stop)'})
            else:
                request.session['chat_state'] = 'ownership_proof'
                return JsonResponse({'response': f'✅ Rent Price: ₹{price}/day\n\n📄 Please Upload Ownership Proof\n(PDF or Image file - invoice, receipt, registration, etc.)\n\n(Type "cancel" to stop)'})
        else:
            return JsonResponse({'response': 'Please enter a valid price amount:\n• Numbers: "5000"\n• With currency: "₹5000"\n• Written: "five thousand"\n\n(Type "cancel" to stop)'})

    elif state == 'purchase_price':
        price = NLPProcessor.extract_price(original_message)
        if price is not None and price > 0:
            data['purchase_price'] = price
            request.session['chat_state'] = 'purchase_date'
            return JsonResponse({'response': f'✅ Purchase Price: ₹{price}\n\n📅 When did you purchase it?\n(Format: DD-MM-YYYY, e.g., "15-03-2023")\n\n(Type "cancel" to stop)'})
        else:
            return JsonResponse({'response': 'Please enter a valid purchase price:\n• Numbers: "500000"\n• With currency: "₹500000"\n• Written: "five lakh"\n\n(Type "cancel" to stop)'})

    elif state == 'purchase_date':
        parsed_date = NLPProcessor.extract_date(original_message)
        if parsed_date:
            data['purchase_date'] = parsed_date
            request.session['chat_state'] = 'ownership_proof'
            return JsonResponse({'response': f'✅ Purchase Date: {parsed_date}\n\n📄 Please Upload Ownership Proof\n(PDF or Image - invoice, receipt, registration document, etc.)\n\n(Type "cancel" to stop)'})
        else:
            return JsonResponse({'response': 'Please enter date in DD-MM-YYYY format:\n• "15-03-2023"\n• "01-12-2022"\n• Or try: "yesterday", "last month"\n\n(Type "cancel" to stop)'})

    elif state == 'ownership_proof':
        return JsonResponse({'response': '📄 Waiting for ownership proof upload...\n\nPlease use the file upload button above to select your document.\nIf you don\'t see the upload button, try refreshing the page.\n\n💡 Accepted formats: PDF, JPG, PNG\n\n(Type "cancel" to stop)'})

    elif state == 'equipment_images':
        if intent == 'done' and confidence > 0.8:
            if not data.get('equipment_images') or len(data.get('equipment_images', [])) == 0:
                return JsonResponse({'response': '📸 Please upload at least one equipment image before proceeding.\n\nUse the file upload button above to select photos.\n\n(Type "cancel" to stop)'})
            request.session['chat_state'] = 'confirmation'
            return create_confirmation_message(data)
        elif intent == 'more' and confidence > 0.8 or message in ['more', 'add more', 'upload more', 'additional']:
            image_count = len(data.get('equipment_images', []))
            return JsonResponse({
                'response': f'📸 You currently have {image_count} image(s) uploaded.\n\nSelect more images using the file dialog above to upload additional photos.\n\n(Type "done" when finished or "cancel" to stop)',
                'trigger_upload': True
            })
        else:
            image_count = len(data.get('equipment_images', []))
            if image_count > 0:
                return JsonResponse({'response': f'📸 You have uploaded {image_count} image(s).\n\n• Type "more" to upload additional images\n• Type "done" to proceed\n• Type "cancel" to stop'})
            else:
                return JsonResponse({'response': '📸 Please upload equipment images using the file upload button above.\n\nYou can select multiple images at once.\nIf the upload button doesn\'t appear, try refreshing the page.\n\n(Type "cancel" to stop)'})

    elif state == 'confirmation':
        if message in ['yes', 'y', 'confirm', 'submit', 'ok', 'sure']:
            return save_equipment(request, data)
        else:
            request.session['chat_state'] = 'start'
            # Clean up any uploaded temp files before clearing
            try:
                cleanup_temp_uploads(request.session.get('equipment_data', {}))
            except Exception:
                pass
            request.session['equipment_data'] = {}
            return JsonResponse({'response': '❌ Submission cancelled. Any uploaded files have been removed.\n\nSay "add equipment" to start a new registration.'})

    # New states for deletion flow
    elif state == 'display_seller_equipment':
        # This state is primarily for displaying the list. The user's next message will be the code.
        # We just need to ensure the state transitions correctly.
        # The actual display logic is in the `display_seller_equipment` function called earlier.
        # If the user types something here, it's assumed to be the equipment code.
        return ask_equipment_code_to_delete(request, original_message) # Pass the message to the next step

    # New states for edit flow
    elif state == 'display_seller_equipment_edit':
        # After listing, any input is treated as the equipment code
        return ask_equipment_code_to_edit(request, original_message)

    elif state == 'ask_equipment_code_to_edit':
        equipment_code = original_message.upper().strip()
        if not re.match(r'^EQ\d{4}$', equipment_code):
            return JsonResponse({'response': 'Invalid Equipment Code format. Please enter a code like "EQ0001".\n\n(Type "cancel" to stop)'})

        seller_id = request.session.get('seller_id')
        if not seller_id:
            return JsonResponse({'response': '❌ Session expired. Please log in again.'})

        try:
            equipment = Equipment.objects.get(equipment_code=equipment_code, seller_id=seller_id, is_approved=True)
            request.session['equipment_data'] = {
                'edit_equipment_code': equipment_code,
                'pending_edits': {}
            }
            request.session['chat_state'] = 'edit_field_selection'
            return JsonResponse({'response': get_edit_intro_message(equipment)})
        except Equipment.DoesNotExist:
            return JsonResponse({'response': f'Equipment with code "{equipment_code}" not found among your approved items.\n\n(Type "cancel" to stop)'})

    elif state == 'edit_field_selection':
        # Determine which field the user wants to edit
        selection = message
        seller_id = request.session.get('seller_id')
        data = request.session.get('equipment_data', {})
        code = data.get('edit_equipment_code')
        if not seller_id or not code:
            return JsonResponse({'response': '❌ Session expired. Please log in again.'})
        try:
            equipment = Equipment.objects.get(equipment_code=code, seller_id=seller_id)
        except Equipment.DoesNotExist:
            return JsonResponse({'response': 'Equipment not found. Please restart edit.'})

        field_map = build_editable_fields_map(equipment)
        normalized_key = normalize_field_choice(selection, field_map)
        if normalized_key is None:
            return JsonResponse({'response': get_edit_menu_message(equipment)})
        # If user chose to save
        if normalized_key == '::save':
            pending = data.get('pending_edits', {})
            if not pending:
                return JsonResponse({'response': 'No pending changes to save. Choose a field to edit first.\n\n' + get_edit_menu_message(equipment)})
            # Ask for confirmation
            request.session['chat_state'] = 'confirm_save_edits'
            summary = get_pending_edits_summary_message(equipment, pending)
            return JsonResponse({'response': summary + "\n\nConfirm save? Type 'yes' to apply changes or 'no' to continue editing."})

        # Store which field is being edited
        request.session['equipment_data']['current_edit_field'] = normalized_key
        request.session['chat_state'] = 'edit_field_value'
        return JsonResponse({'response': prompt_for_field_value(normalized_key, equipment)})

    elif state == 'edit_field_value':
        seller_id = request.session.get('seller_id')
        data = request.session.get('equipment_data', {})
        code = data.get('edit_equipment_code')
        field_key = data.get('current_edit_field')
        if not seller_id or not code or not field_key:
            return JsonResponse({'response': '❌ Session expired. Please log in again.'})
        try:
            equipment = Equipment.objects.get(equipment_code=code, seller_id=seller_id)
        except Equipment.DoesNotExist:
            return JsonResponse({'response': 'Equipment not found. Please restart edit.'})

        # Validate and stage the value
        ok, parsed_value, error_msg = validate_and_parse_field_value(field_key, original_message)
        if not ok:
            return JsonResponse({'response': error_msg})

        # Stage the change
        pending = data.get('pending_edits', {})
        pending[field_key] = parsed_value
        request.session['equipment_data']['pending_edits'] = pending
        request.session['equipment_data'].pop('current_edit_field', None)
        request.session['chat_state'] = 'edit_field_selection'

        # Offer to edit more or save
        return JsonResponse({'response': get_pending_edits_summary_message(equipment, pending)})

    elif state == 'confirm_save_edits':
        if message in ['yes', 'y', 'confirm', 'save']:
            return save_pending_edits(request)
        else:
            request.session['chat_state'] = 'edit_field_selection'
            return JsonResponse({'response': 'Okay, we won\'t save yet. You can continue editing fields.\n\n' + get_edit_menu_message(None)})

    # If user asks a data question mid-flow, answer without breaking current state
    if intent == 'seller_query' and confidence > 0.75:
        return answer_seller_database_question(request, original_message)

    # If user sends acknowledgement mid-flow, respond contextually
    if intent == 'acknowledgement' and confidence > 0.75:
        return contextual_acknowledgement(request)

    elif state == 'ask_equipment_code_to_delete':
        equipment_code = original_message.upper().strip()
        if not re.match(r'^EQ\d{4}$', equipment_code):
            return JsonResponse({'response': 'Invalid Equipment Code format. Please enter a code like "EQ0001".\n\n(Type "cancel" to stop)'})

        seller_id = request.session.get('seller_id')
        if not seller_id:
            return JsonResponse({'response': '❌ Session expired. Please log in again.'})

        try:
            equipment = Equipment.objects.get(equipment_code=equipment_code, seller_id=seller_id)
            if not equipment.is_approved:
                return JsonResponse({'response': f'Equipment "{equipment_code}" is not yet approved or cannot be deleted. Only approved equipment can be deleted via this chat.'})

            request.session['equipment_data']['equipment_to_delete_code'] = equipment_code
            request.session['chat_state'] = 'confirm_delete_equipment'
            return JsonResponse({
                'response': f'Are you sure you want to delete the following equipment?\n\n'
                            f'**Name:** {equipment.name}\n'
                            f'**Brand:** {equipment.brand}\n'
                            f'**Model:** {equipment.model}\n'
                            f'**Code:** {equipment.equipment_code}\n\n'
                            f'Type "yes" to confirm deletion or "no" to cancel.'
            })
        except Equipment.DoesNotExist:
            return JsonResponse({'response': f'Equipment with code "{equipment_code}" not found or you do not have permission to delete it.\n\n(Type "cancel" to stop)'})

    elif state == 'confirm_delete_equipment':
        if message in ['no', 'n']:
            request.session['chat_state'] = 'start'
            request.session['equipment_data'] = {}
            return JsonResponse({'response': 'Deletion cancelled. No equipment was removed.'})
        elif message in ['yes', 'y', 'confirm']:
            equipment_code = data.get('equipment_to_delete_code')
            if not equipment_code:
                return JsonResponse({'response': 'Error: Equipment code not found in session. Please restart the deletion process.'})

            return delete_equipment_from_db(request, equipment_code)
        else:
            return JsonResponse({'response': 'Please confirm by typing "yes" or "no".'})

    return JsonResponse({'response': 'I didn\'t understand that. Type "help" for assistance or "cancel" to stop the current process.'})

def handle_cancel(request):
    # Delete any uploaded temp files stored in session before clearing
    try:
        cleanup_temp_uploads(request.session.get('equipment_data', {}))
    except Exception:
        pass
    request.session['chat_state'] = 'start'
    request.session['equipment_data'] = {}
    return JsonResponse({'response': '❌ Process cancelled. Any uploaded files have been removed.\n\nSay "add equipment", "register machine", "upload equipment", or "delete equipment" to start fresh.'})

def cleanup_temp_uploads(data):
    """Remove ownership proof and equipment images uploaded during an incomplete session.
    Expects paths relative to MEDIA_ROOT stored in session equipment_data.
    """
    try:
        # Ownership proof
        proof_path = data.get('ownership_proof')
        if proof_path:
            abs_proof_path = os.path.join(settings.MEDIA_ROOT, proof_path)
            if os.path.exists(abs_proof_path):
                try:
                    os.remove(abs_proof_path)
                except Exception:
                    pass
    except Exception:
        pass
    try:
        # Equipment images
        for img_rel in data.get('equipment_images', []) or []:
            abs_img_path = os.path.join(settings.MEDIA_ROOT, img_rel)
            if os.path.exists(abs_img_path):
                try:
                    os.remove(abs_img_path)
                except Exception:
                    pass
    except Exception:
        pass

def create_confirmation_message(data):
    message = "📋 **Equipment Registration Summary**\n\n"
    message += f"🏗️ **Name:** {data.get('name', 'N/A')}\n"
    message += f"🏭 **Brand:** {data.get('brand', 'N/A')}\n"
    message += f"🔧 **Model:** {data.get('model', 'N/A')}\n"
    message += f"⚙️ **Condition:** {data.get('condition', 'N/A')}\n"
    message += f"📝 **Description:** {data.get('description', 'N/A')}\n"
    availability = []
    if data.get('is_for_rent'):
        availability.append(f"Rent (₹{data.get('rent_price_per_day', 0)}/day)")
    if data.get('is_for_purchase'):
        availability.append(f"Sale (₹{data.get('purchase_price', 0)})")
    message += f"💰 **Available for:** {' & '.join(availability)}\n"
    if data.get('purchase_date'):
        message += f"📅 **Purchase Date:** {data.get('purchase_date')}\n"
    image_count = len(data.get('equipment_images', []))
    message += f"📸 **Images:** {image_count} uploaded\n"
    message += f"📄 **Ownership Proof:** Uploaded\n\n"
    message += "✅ **Confirm submission?** (Type 'yes' to submit or 'no' to cancel)\n\n"
    message += "(Type 'cancel' to stop)"
    return JsonResponse({'response': message})

def save_equipment(request, data):
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return JsonResponse({'response': '❌ Session expired. Please log in again.'})
    try:
        seller = Seller.objects.get(id=seller_id)
        equipment = Equipment(
            seller=seller,
            name=data['name'],
            brand=data['brand'],
            model=data['model'],
            condition=data['condition'],
            description=data['description'],
            is_for_rent=data.get('is_for_rent', False),
            is_for_purchase=data.get('is_for_purchase', False),
            rent_price_per_day=data.get('rent_price_per_day'),
            purchase_price=data.get('purchase_price'),
            purchase_date=data.get('purchase_date'),
            ownership_proof=data.get('ownership_proof'),
            is_approved=False
        )
        equipment.save()
        for img_path in data.get('equipment_images', []):
            EquipmentImage.objects.create(equipment=equipment, image=img_path)
        
        # Send email to admin for approval
        subject = 'New Equipment Submitted for Approval'
        admin_email = 'krishirent80@gmail.com' # Replace with your admin email
        context = {
            'seller': seller,
            'equipment': equipment,
        }
        message = render_to_string('seller/request.html', context)
        send_mail(
            subject,
            '', # plain text message optional
            settings.DEFAULT_FROM_EMAIL,
            [admin_email],
            html_message=message
        )

        request.session['chat_state'] = 'start'
        request.session['equipment_data'] = {}
        return JsonResponse({'response': '🎉 **Success!** Your equipment has been submitted for approval.\n\n📧 You\'ll receive an email notification once it\'s reviewed.\n📱 Check your dashboard for status updates.\n\n💡 Want to add more equipment? Just say "add equipment"!'})
    except Exception as e:
        return JsonResponse({'response': f'❌ Error saving equipment: {str(e)}\n\nPlease try again or contact support.'})

def delete_equipment_from_db(request, equipment_code):
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return JsonResponse({'response': '❌ Session expired. Please log in again.'})

    try:
        equipment = Equipment.objects.get(equipment_code=equipment_code, seller_id=seller_id)
        
        # Ensure only approved equipment can be deleted via this flow
        if not equipment.is_approved:
            return JsonResponse({'response': f'Equipment "{equipment_code}" is not yet approved or cannot be deleted. Only approved equipment can be deleted via this chat.'})

        equipment_name = equipment.name # Store name before deletion

        # Delete ownership proof file
        if equipment.ownership_proof:
            file_path = os.path.join(settings.MEDIA_ROOT, equipment.ownership_proof.name)
            if os.path.exists(file_path):
                os.remove(file_path)
                # print(f"Deleted ownership proof file: {file_path}") # For debugging
            # else:
                # print(f"Ownership proof file not found: {file_path}") # For debugging

        # Delete associated equipment image files
        for img in equipment.images.all():
            if img.image:
                file_path = os.path.join(settings.MEDIA_ROOT, img.image.name)
                if os.path.exists(file_path):
                    os.remove(file_path)
                    # print(f"Deleted equipment image file: {file_path}") # For debugging
                # else:
                    # print(f"Equipment image file not found: {file_path}") # For debugging
        
        # Now delete the equipment object, which will cascade delete EquipmentImage records
        equipment.delete()
        
        request.session['chat_state'] = 'start'
        request.session['equipment_data'] = {}
        return JsonResponse({'response': f'✅ Equipment "{equipment_name}" (Code: {equipment_code}) and all its associated files have been successfully deleted.'})
    except Equipment.DoesNotExist:
        return JsonResponse({'response': f'Error: Equipment with code "{equipment_code}" not found or you do not have permission to delete it.'})
    except Exception as e:
        return JsonResponse({'response': f'❌ An error occurred during deletion: {str(e)}. Please try again.'})

def display_seller_equipment_for_edit(request):
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return JsonResponse({'response': '❌ Session expired. Please log in again.'})

    try:
        seller_equipment = Equipment.objects.filter(seller_id=seller_id, is_approved=True).order_by('equipment_code')
        if not seller_equipment.exists():
            request.session['chat_state'] = 'start'
            return JsonResponse({'response': 'You currently have no approved equipment to edit.'})

        message = "📋 **Your Approved Equipment (Editable):**\n\n"
        for eq in seller_equipment:
            message += f"• **Code:** {eq.equipment_code}\n"
            message += f"  **Name:** {eq.name}\n"
            message += f"  **Brand:** {eq.brand}\n"
            message += f"  **Model:** {eq.model}\n"
            message += f"  **Condition:** {eq.condition}\n\n"

        message += "Please enter the **Equipment Code** of the item you wish to edit (e.g., 'EQ0001').\n\n(Type 'cancel' to stop)"

        request.session['chat_state'] = 'ask_equipment_code_to_edit'
        return JsonResponse({'response': message})
    except Exception as e:
        request.session['chat_state'] = 'start'
        request.session['equipment_data'] = {}
        return JsonResponse({'response': f'❌ Error fetching your equipment: {str(e)}. Please try again.'})

def ask_equipment_code_to_edit(request, message):
    # Helper to funnel code entry into the right state
    request.session['chat_state'] = 'ask_equipment_code_to_edit'
    return process_chatbot_message(request, message)

def build_editable_fields_map(equipment):
    # Map user-friendly names to model fields
    fields = {
        'name': 'name',
        'brand': 'brand',
        'model': 'model',
        'condition': 'condition',
        'description': 'description',
    }
    if equipment.is_for_rent:
        fields['rent price'] = 'rent_price_per_day'
    if equipment.is_for_purchase:
        fields['purchase price'] = 'purchase_price'
        fields['purchase date'] = 'purchase_date'
    return fields

def normalize_field_choice(user_input, field_map):
    text = (user_input or '').lower().strip()
    # quick actions
    if text in ['save', 'submit', 'done', 'finish']:
        return '::save'
    for k in field_map.keys():
        if k in text:
            return field_map[k]
    # also allow direct model keys
    for v in field_map.values():
        if v in text:
            return v
    return None

def prompt_for_field_value(field_key, equipment):
    prompts = {
        'name': 'Enter new Name:',
        'brand': 'Enter new Brand:',
        'model': 'Enter new Model:',
        'condition': 'Enter Condition (New/Used):',
        'description': 'Enter new Description:',
        'rent_price_per_day': 'Enter new Rent Price Per Day (number):',
        'purchase_price': 'Enter new Purchase Price (number):',
        'purchase_date': 'Enter new Purchase Date (DD-MM-YYYY):',
    }
    return f"You selected to edit '{field_key}'. {prompts.get(field_key, 'Enter new value:')}\n\n(Type 'cancel' to stop)"

def validate_and_parse_field_value(field_key, message):
    original_message = message.strip()
    if field_key in ['name', 'brand', 'model', 'description']:
        if not original_message:
            return False, None, 'Please provide a non-empty value.'
        return True, original_message, f'Invalid value for {field_key}.'
    if field_key == 'condition':
        normalized = NLPProcessor.normalize_condition(original_message)
        if not normalized or normalized not in ['New', 'Used']:
            return False, None, 'Please enter Condition as New or Used.'
        return True, normalized, None
    if field_key in ['rent_price_per_day', 'purchase_price']:
        price = NLPProcessor.extract_price(original_message)
        if price is None or price <= 0:
            return False, None, 'Please enter a valid positive number for price.'
        return True, price, None
    if field_key == 'purchase_date':
        parsed = NLPProcessor.extract_date(original_message)
        if not parsed:
            return False, None, 'Please enter date in DD-MM-YYYY (or similar) format.'
        return True, parsed, None
    return False, None, 'Unsupported field.'

def get_edit_intro_message(equipment):
    base = (
        f"Editing Equipment {equipment.equipment_code}\n\n"
        f"• Name: {equipment.name}\n"
        f"• Brand: {equipment.brand}\n"
        f"• Model: {equipment.model}\n"
        f"• Condition: {equipment.condition}\n"
        f"• Description: {equipment.description[:120]}{'...' if len(equipment.description) > 120 else ''}\n"
    )
    return base + "\n" + get_edit_menu_message(equipment)

def get_edit_menu_message(equipment):
    parts = [
        "What would you like to edit? Type one: name, brand, model, condition, description, rent price, purchase price, purchase date.",
        "Type 'save' when you're done to apply all changes.",
        "(Type 'cancel' to stop)"
    ]
    return "\n".join(parts)

def get_pending_edits_summary_message(equipment, pending):
    msg = "✅ Change staged. Current pending edits:\n"
    for k, v in pending.items():
        msg += f"• {k.replace('_', ' ').title()}: {v}\n"
    msg += "\nType the next field to edit, or type 'save' to apply changes."
    # If user types 'save' next, switch to confirm state
    request_msg = get_edit_menu_message(equipment)
    return msg + "\n\n" + request_msg

def save_pending_edits(request):
    seller_id = request.session.get('seller_id')
    data = request.session.get('equipment_data', {})
    code = data.get('edit_equipment_code')
    pending = data.get('pending_edits', {})
    if not seller_id or not code or not pending:
        return JsonResponse({'response': 'No changes to save.'})
    try:
        equipment = Equipment.objects.get(equipment_code=code, seller_id=seller_id)
        for field, value in pending.items():
            setattr(equipment, field, value)
        equipment.save()
        request.session['chat_state'] = 'start'
        request.session['equipment_data'] = {}
        return JsonResponse({'response': f"✅ Changes saved for equipment {equipment.equipment_code}."})
    except Equipment.DoesNotExist:
        return JsonResponse({'response': 'Equipment not found during save.'})
    except Exception as e:
        return JsonResponse({'response': f'❌ Failed to save changes: {str(e)}'})

def answer_seller_database_question(request, message):
    """Answer questions about the logged-in seller's data (counts, lists, details)."""
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return JsonResponse({'response': '❌ Session expired. Please log in again.'})

    text = (message or '').lower()
    qs = Equipment.objects.filter(seller_id=seller_id)

    # Filters
    approved = 'approved' in text or 'verified' in text
    pending = 'pending' in text or 'not approved' in text or 'unapproved' in text
    for_rent = 'rent' in text or 'rental' in text
    for_sell = 'sell' in text or 'sale' in text or 'purchase' in text

    if approved and not pending:
        qs = qs.filter(is_approved=True)
    elif pending and not approved:
        qs = qs.filter(is_approved=False)

    if for_rent and not for_sell:
        qs = qs.filter(is_for_rent=True)
    elif for_sell and not for_rent:
        qs = qs.filter(is_for_purchase=True)

    # Count queries
    if re.search(r'^(how many|count|number of)\b', text) or 'how many' in text:
        count = qs.count()
        qualifiers = []
        if approved: qualifiers.append('approved')
        if pending: qualifiers.append('pending')
        if for_rent: qualifiers.append('for rent')
        if for_sell: qualifiers.append('for sale')
        qdesc = ' '.join(qualifiers) if qualifiers else 'total'
        return JsonResponse({'response': f'📊 You have {count} {qdesc} equipment item(s).'})

    # Details by equipment code
    code_match = re.search(r'\b(eq\d{4})\b', text)
    if code_match:
        code = code_match.group(1).upper()
        try:
            eq = Equipment.objects.get(seller_id=seller_id, equipment_code=code)
            details = (
                f"📄 Details for {eq.equipment_code}\n"
                f"• Name: {eq.name}\n"
                f"• Brand: {eq.brand}\n"
                f"• Model: {eq.model}\n"
                f"• Condition: {eq.condition}\n"
                f"• Approved: {'Yes' if eq.is_approved else 'No'}\n"
                f"• For Rent: {'Yes' if eq.is_for_rent else 'No'}\n"
                f"• Rent/Day: {eq.rent_price_per_day or 'N/A'}\n"
                f"• For Sale: {'Yes' if eq.is_for_purchase else 'No'}\n"
                f"• Price: {eq.purchase_price or 'N/A'}\n"
                f"• Purchase Date: {eq.purchase_date or 'N/A'}\n"
            )
            return JsonResponse({'response': details})
        except Equipment.DoesNotExist:
            return JsonResponse({'response': f'No equipment found with code {code} in your account.'})

    # List queries
    if re.search(r'\b(list|show|display)\b', text):
        items = qs.order_by('-created_at')[:10]
        if not items:
            return JsonResponse({'response': 'No matching equipment found.'})
        msg = '📋 Your equipment:\n\n'
        for eq in items:
            tags = []
            if eq.is_approved: tags.append('Approved')
            if eq.is_for_rent: tags.append('Rent')
            if eq.is_for_purchase: tags.append('Sale')
            tag_str = f" ({', '.join(tags)})" if tags else ''
            msg += f"• {eq.name} — {eq.brand} {eq.model} — Code: {eq.equipment_code}{tag_str}\n"
        return JsonResponse({'response': msg})

    # Simple seller info
    if 'my email' in text:
        try:
            seller = Seller.objects.get(id=seller_id)
            return JsonResponse({'response': f'📧 Your registered email: {seller.email}'})
        except Seller.DoesNotExist:
            pass

    # Fallback guidance
    help_msg = (
        "I can answer questions about your equipment. Try:\n"
        "• How many approved equipments do I have?\n"
        "• List my rent equipments\n"
        "• Show pending equipments\n"
        "• Details for EQ0001\n"
    )
    return JsonResponse({'response': help_msg})

def contextual_acknowledgement(request):
    """Return a short, friendly, state-aware acknowledgement without altering flow."""
    state = request.session.get('chat_state', 'start')
    data = request.session.get('equipment_data', {})

    # Map states to concise reminders
    state_hints = {
        'ask_name': "Let's continue. 🏗️ What's the Equipment Name?",
        'ask_brand': "🏭 What's the Brand/Manufacturer?",
        'ask_model': "🔧 What's the Model?",
        'condition': "⚙️ Please specify Condition: New or Used.",
        'description': "📝 Please add a Description.",
        'rent_or_sell': "💰 Is this for Rent or Sell?",
        'rent_price': "💵 Enter Rent Price Per Day.",
        'purchase_price': "💵 Enter Purchase Price.",
        'purchase_date': "📅 Enter Purchase Date (DD-MM-YYYY).",
        'ownership_proof': "📄 Please upload Ownership Proof when ready.",
        'equipment_images': "📸 Upload Equipment Images (type 'done' when finished).",
        'confirmation': "✅ Please confirm submission (yes/no).",
        'display_seller_equipment': "Please enter the Equipment Code to delete (e.g., EQ0001).",
        'ask_equipment_code_to_delete': "Enter the Equipment Code to delete (e.g., EQ0001).",
        'display_seller_equipment_edit': "Please enter the Equipment Code to edit (e.g., EQ0001).",
        'ask_equipment_code_to_edit': "Enter the Equipment Code to edit (e.g., EQ0001).",
        'edit_field_selection': "What would you like to edit? Type: name, brand, model, condition, description, rent price, purchase price, purchase date. Type 'save' to apply changes.",
    }

    # If editing a field value, re-prompt the exact field
    if state == 'edit_field_value':
        field_key = data.get('current_edit_field')
        code = data.get('edit_equipment_code')
        seller_id = request.session.get('seller_id')
        if field_key and code and seller_id:
            try:
                eq = Equipment.objects.get(equipment_code=code, seller_id=seller_id)
                return JsonResponse({'response': '👍 Noted. ' + prompt_for_field_value(field_key, eq)})
            except Equipment.DoesNotExist:
                pass
        return JsonResponse({'response': '👍 Noted. Please provide the new value.'})

    hint = state_hints.get(state)
    if hint:
        return JsonResponse({'response': f'👍 {hint}'})

    # Default idle acknowledgement
    return JsonResponse({'response': '👍 Noted. How can I assist you next? You can say "add equipment", "edit equipment", or ask about your equipment (e.g., "How many approved do I have?")'})

def display_seller_equipment(request):
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return JsonResponse({'response': '❌ Session expired. Please log in again.'})

    try:
        seller_equipment = Equipment.objects.filter(seller_id=seller_id, is_approved=True).order_by('equipment_code')
        if not seller_equipment.exists():
            request.session['chat_state'] = 'start' # Reset state if no equipment
            return JsonResponse({'response': 'You currently have no approved equipment listed. Nothing to delete.'})

        message = "📋 **Your Approved Equipment:**\n\n"
        for eq in seller_equipment:
            message += f"• **Code:** {eq.equipment_code}\n"
            message += f"  **Name:** {eq.name}\n"
            message += f"  **Brand:** {eq.brand}\n"
            message += f"  **Model:** {eq.model}\n"
            message += f"  **Condition:** {eq.condition}\n"
            availability = []
            if eq.is_for_rent:
                availability.append(f"Rent (₹{eq.rent_price_per_day or 'N/A'}/day)")
            if eq.is_for_purchase:
                availability.append(f"Sale (₹{eq.purchase_price or 'N/A'})")
            message += f"  **Available for:** {' & '.join(availability) or 'N/A'}\n\n"
        
        message += "Please enter the **Equipment Code** of the item you wish to delete (e.g., 'EQ0001').\n\n(Type 'cancel' to stop)"
        
        request.session['chat_state'] = 'ask_equipment_code_to_delete' # Transition to next state
        return JsonResponse({'response': message})

    except Exception as e:
        request.session['chat_state'] = 'start'
        request.session['equipment_data'] = {}
        return JsonResponse({'response': f'❌ Error fetching your equipment: {str(e)}. Please try again.'})

def get_resume_message(state, data):
    base_data = ""
    if data.get('name'):
        base_data += f"Equipment: {data['name']}"
    if data.get('brand'):
        base_data += f", Brand: {data['brand']}"
    if data.get('model'):
        base_data += f", Model: {data['model']}"
    if base_data:
        base_data = f"\n\n📋 **Current data:** {base_data}"
    resume_messages = {
        'name': 'Resuming equipment registration...\n\n🏗️ What is the Equipment Name?' + base_data,
        'brand': f'Resuming equipment registration...{base_data}\n\n🏭 What\'s the Brand/Manufacturer?',
        'model': f'Resuming equipment registration...{base_data}\n\n🔧 What\'s the Model?',
        'condition': f'Resuming equipment registration...{base_data}\n\n⚙️ What\'s the Condition? (New/Used)',
        'description': f'Resuming equipment registration...{base_data}\n\n📝 Please add a Description:',
        'rent_or_sell': f'Resuming equipment registration...{base_data}\n\n💰 Is this for Rent or Sell?',
        'rent_price': f'Resuming equipment registration...{base_data}\n\n💵 What\'s the Rent Price Per Day?',
        'purchase_price': f'Resuming equipment registration...{base_data}\n\n💰 What\'s the Purchase Price?',
        'purchase_date': f'Resuming equipment registration...{base_data}\n\n📅 When did you purchase it? (DD-MM-YYYY)',
        'ownership_proof': f'Resuming equipment registration...{base_data}\n\n📄 Please Upload Ownership Proof',
        'equipment_images': f'Resuming equipment registration...{base_data}\n\n📸 Upload equipment images or type "done" to proceed',
        'confirmation': f'Resuming equipment registration...{base_data}\n\n✅ Ready to submit? (yes/no)',
        'display_seller_equipment': 'Resuming equipment deletion...\n\n📋 Here is your approved equipment list. Please provide the Equipment Code to delete (e.g., "EQ0001").',
        'ask_equipment_code_to_delete': 'Resuming equipment deletion...\n\n🗑️ Please provide the Equipment Code to delete (e.g., "EQ0001").',
        'confirm_delete_equipment': 'Resuming equipment deletion...\n\nAre you sure you want to delete this equipment? Type "yes" to confirm or "no" to cancel.'
    }
    message = resume_messages.get(state, 'Resuming from the beginning. Say "add equipment" to start.')
    return JsonResponse({'response': message})
