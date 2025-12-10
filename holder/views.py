from django.shortcuts import render,redirect,get_object_or_404
from .models import Seller,Equipment,EquipmentImage
from farmer.models import BuyerNotification,EquipmentRequest, PurchasePayment
from django.contrib import messages
from django.core.mail import send_mail
import random
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils import timezone
from datetime import timedelta
import os
from django.conf import settings
import datetime
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.csrf import csrf_exempt
from .chatbot import process_chatbot_message, cleanup_temp_uploads
from django.core.files.storage import FileSystemStorage
from decimal import Decimal
from django.apps import apps
from django.db.models import Exists, OuterRef

# Fallback: ensure EquipmentRequest is available (handles rare import timing issues)
try:
    EquipmentRequest
except NameError:  # pragma: no cover
    EquipmentRequest = apps.get_model('farmer', 'EquipmentRequest')

def index(request):
    return render(request, 'index.html')

def email_login(request):
    if request.method == 'POST':
        email = request.POST.get('email')
        otp = str(random.randint(100000, 999999))

        seller, created = Seller.objects.get_or_create(email=email)

        if seller.is_blocked:
            # Store email in session for use on blocked page if needed
            request.session['blocked_email'] = email
            return redirect('blocked_page')

        seller.otp = otp
        seller.otp_created_at = timezone.now()
        seller.save()

        html_content = render_to_string('seller/otp_email.html', {'otp': otp})

        email_message = EmailMultiAlternatives(
            subject='Your OTP for Login',
            body='Please view this email in HTML format to see your OTP.',
            from_email='krishirent80@gmail.com',
            to=[email],
        )
        email_message.attach_alternative(html_content, "text/html")
        email_message.send()

        request.session['email'] = email
        return redirect('verify_otp')

    return render(request, 'seller/login.html')

def verify_otp(request):
    email = request.session.get('email')
    if not email:
        return redirect('email_login')

    if request.method == 'POST':
        otp_entered = request.POST.get('otp')
        try:
            seller = Seller.objects.get(email=email, otp=otp_entered)

            # Check if OTP is within 5 minutes
            if timezone.now() - seller.otp_created_at > timedelta(minutes=5):
                messages.error(request, "OTP has expired. Please request a new one.")
                return redirect('verify_otp')  # Optionally, you can resend OTP here

            request.session['seller_id'] = seller.id
            return redirect('home')

        except Seller.DoesNotExist:
            messages.error(request, "Invalid OTP. Please try again.")
            return redirect('verify_otp')

    return render(request, 'seller/verify_otp.html')

def resend_otp(request):
    email = request.session.get('email')
    if not email:
        return redirect('email_login')

    otp = str(random.randint(100000, 999999))
    try:
        seller = Seller.objects.get(email=email)
        seller.otp = otp
        seller.otp_created_at = timezone.now()
        seller.save()

        # Render the same HTML email template
        html_content = render_to_string('seller/otp_email.html', {'otp': otp})

        # Send the HTML email
        email_message = EmailMultiAlternatives(
            subject='Your New OTP for Login',
            body='Please view this email in HTML format to see your OTP.',  # Fallback for plain text
            from_email='krishirent80@gmail.com',
            to=[email],
        )
        email_message.attach_alternative(html_content, "text/html")
        email_message.send()

        messages.success(request, "A new OTP has been sent to your email.")
        return redirect('verify_otp')

    except Seller.DoesNotExist:
        messages.error(request, "Error occurred. Please try again.")
        return redirect('email_login')

def home(request):
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return redirect('email_login')

    seller = Seller.objects.get(id=seller_id)

    # Set username if not already set
    if not seller.username:
        seller.username = ''.join(filter(str.isalpha, seller.email.split('@')[0]))
        seller.save()

    if request.method == 'POST':
        seller.phone = request.POST.get('phone')

        lat = request.POST.get('latitude')
        lon = request.POST.get('longitude')
        location = request.POST.get('location')

        # Only update lat/lon/location if provided (i.e., if " Get Location" was clicked)
        if lat and lon:
            try:
                seller.latitude = float(lat)
                seller.longitude = float(lon)
            except ValueError:
                pass  # Ignore invalid float conversion

        if location:
            seller.location = location

        seller.save()

    highlight_profile = request.GET.get('highlight_profile') == '1'

    return render(request, 'seller/home.html', {
        'seller': seller,
        'highlight_profile': highlight_profile,
    })


def logout(request):
    # Cleanup any uploaded temp files tied to this session before flushing
    try:
        cleanup_temp_uploads(request.session.get('equipment_data', {}))
    except Exception:
        pass
    request.session.flush()
    return redirect('email_login')

def add_equipment(request):
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return redirect('email_login')

    try:
        seller = Seller.objects.get(id=seller_id)
    except Seller.DoesNotExist:
        return redirect('email_login')

    if request.method == 'POST':
        # Block submission if profile incomplete
        if not seller.phone or not seller.location:
            return render(request, 'Seller/add_equipment.html', {
                'seller': seller,
                'profile_incomplete': True,
            })

        name = request.POST.get('name')
        brand = request.POST.get('brand')
        model = request.POST.get('model')
        condition = request.POST.get('condition')
        description = request.POST.get('description')
        is_for_rent = request.POST.get('is_for_rent') == 'on'
        is_for_purchase = request.POST.get('is_for_purchase') == 'on'
        rent_price = request.POST.get('rent_price') or None
        purchase_price = request.POST.get('purchase_price') or None
        purchase_date = request.POST.get('purchase_date') or None
        ownership_proof = request.FILES.get('ownership_proof')

        equipment = Equipment.objects.create(
            seller=seller,
            name=name,
            brand=brand,
            model=model,
            condition=condition,
            description=description,
            is_for_rent=is_for_rent,
            is_for_purchase=is_for_purchase,
            rent_price_per_day=rent_price,
            purchase_price=purchase_price,
            purchase_date=purchase_date,
            ownership_proof=ownership_proof
        )

        for img in request.FILES.getlist('images'):
            EquipmentImage.objects.create(equipment=equipment, image=img)

        # Send email to admin for approval
        subject = 'New Equipment Submitted for Approval'
        admin_email = 'krishirent80@gmail.com'  # Replace with your admin email

        context = {
            'seller': seller,
            'equipment': equipment,
        }

        message = render_to_string('seller/request.html', context)

        send_mail(
            subject,
            '',  # plain text message optional
            settings.DEFAULT_FROM_EMAIL,
            [admin_email],
            html_message=message
        )

        return redirect('equipment_success')

    return render(request, 'Seller/add_equipment.html', {'seller': seller})

def equipment_success(request):
    return render(request, 'seller/success.html')

from django.db.models import OuterRef, Exists
from farmer.models import EquipmentRequest, PurchasePayment
from farmer.models import ComplaintReview

def manage_equipment(request):
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return redirect('email_login')
    
    if request.method == 'POST':
        equipment_id = request.POST.get('equipment_id')
        equipment = get_object_or_404(Equipment, id=equipment_id, seller_id=seller_id)
        
        # Update fields
        equipment.name = request.POST.get('name')
        equipment.brand = request.POST.get('brand')
        equipment.model = request.POST.get('model')
        equipment.condition = request.POST.get('condition')
        equipment.description = request.POST.get('description')
        if equipment.is_for_rent:
            equipment.rent_price_per_day = request.POST.get('rent_price_per_day') or None
        if equipment.is_for_purchase:
            equipment.purchase_price = request.POST.get('purchase_price') or None
        equipment.save()
        
        # Handle additional image uploads
        for img in request.FILES.getlist('images'):
            EquipmentImage.objects.create(equipment=equipment, image=img)
        
        return redirect('manage_equipment')
    
    base_qs = Equipment.objects.filter(seller_id=seller_id, is_approved=True)
    
    # Check if equipment has been sold (successful purchase payment)
    paid_purchase_exists = PurchasePayment.objects.filter(
        equipment_id=OuterRef('pk'),
        status__iexact='paid'
    )
    
    # Check if equipment is currently rented (approved and not returned)
    currently_rented_exists = EquipmentRequest.objects.filter(
        equipment_id=OuterRef('pk'),
        status='approved',
        is_returned=False
    )
    
    # Keep your existing purchase tracking
    any_purchase_exists = PurchasePayment.objects.filter(
        equipment_id=OuterRef('pk')
    )
    
    equipments = (
        base_qs
        .annotate(
            is_sold=Exists(paid_purchase_exists),
            is_currently_rented=Exists(currently_rented_exists),
            had_purchase=Exists(any_purchase_exists)
        )
        .order_by('-created_at')
    )
    
    return render(request, 'seller/manage_equipment.html', {'equipments': equipments})

def delete_equipment(request, equipment_id):
    seller_id = request.session.get('seller_id')
    equipment = get_object_or_404(Equipment, id=equipment_id, seller_id=seller_id)

    # Delete associated images from folder
    for img in equipment.images.all():
        img_path = os.path.join(settings.MEDIA_ROOT, str(img.image))
        if os.path.exists(img_path):
            os.remove(img_path)
        img.delete()

    # Delete ownership proof file from folder
    if equipment.ownership_proof and equipment.ownership_proof.name:
        proof_path = os.path.join(settings.MEDIA_ROOT, equipment.ownership_proof.name)
        if os.path.exists(proof_path):
            os.remove(proof_path)

    # Delete equipment from DB
    equipment.delete()

    return redirect('manage_equipment')

@require_POST
@csrf_protect
def delete_equipment_image(request):
    """
    Simple seller-based image deletion
    """
    try:
        # Check seller session
        seller_id = request.session.get('seller_id')
        if not seller_id:
            return JsonResponse({
                'success': False,
                'message': 'Please log in as a seller'
            })
        
        # Get image ID
        image_id = request.POST.get('image_id')
        if not image_id:
            return JsonResponse({
                'success': False,
                'message': 'Image ID required'
            })
        
        # Get image and verify ownership
        image = get_object_or_404(EquipmentImage, id=image_id)
        equipment = get_object_or_404(Equipment, id=image.equipment.id, seller_id=seller_id)
        
        # Delete file and database record
        if image.image:
            file_path = image.image.path
            if os.path.exists(file_path):
                os.remove(file_path)
                print(f"Deleted file: {file_path}")
        
        image.delete()
        print(f"Deleted image from equipment: {equipment.name}")
        
        return JsonResponse({
            'success': True,
            'message': 'Image deleted successfully'
        })
        
    except Equipment.DoesNotExist:
        return JsonResponse({
            'success': False,
            'message': 'Permission denied or equipment not found'
        })
    except Exception as e:
        print(f"Error: {str(e)}")
        return JsonResponse({
            'success': False,
            'message': 'Failed to delete image'
        })

def blocked_page(request):
    email = request.session.get('blocked_email')
    return render(request, 'seller/blocked.html', {'email': email})


# -------------------- RENTAL REQUESTS --------------------
def rental_requests_view(request):
    seller_email = request.session.get('email')
    if not seller_email:
        return redirect('index')

    try:
        seller = Seller.objects.get(email=seller_email)
    except Seller.DoesNotExist:
        return redirect('index')

    # Get all requests with related data in a single query
    requests = EquipmentRequest.objects.select_related(
        'buyer', 'equipment', 'equipment__seller'
    ).prefetch_related(
        'equipment__images'  # Prefetch related images
    ).filter(
        equipment__seller=seller
    ).order_by('-timestamp')
    
    # Add calculated fields for each request
    enhanced_requests = []
    for req in requests:
        # Calculate rental duration
        duration = (req.to_date - req.from_date).days + 1  # +1 to include both start and end days
        
        # Calculate total cost if rent_price_per_day exists
        total_cost = None
        if req.equipment.rent_price_per_day:
            total_cost = req.equipment.rent_price_per_day * duration
        
        # Add calculated fields to request object
        req.rental_duration = duration
        req.total_cost = total_cost
        enhanced_requests.append(req)
    
    # Calculate summary statistics
    total_requests = requests.count()
    pending_requests = requests.filter(status='pending').count()
    approved_requests = requests.filter(status='approved').count()
    rejected_requests = requests.filter(status='rejected').count()
    paid_deposits = requests.filter(deposit_paid=True).count()
    
    context = {
        'requests': enhanced_requests,
        'seller': seller,
        'summary': {
            'total': total_requests,
            'pending': pending_requests,
            'approved': approved_requests,
            'rejected': rejected_requests,
            'paid_deposits': paid_deposits,
        }
    }
    
    return render(request, 'seller/equipment_requests.html', context)

def update_rental_request_status(request, request_id, action):
    req = get_object_or_404(EquipmentRequest, id=request_id)
    
    # Ensure the request belongs to the logged-in seller
    seller_email = request.session.get('email')
    if not seller_email or req.equipment.seller.email != seller_email:
        return redirect('index')

    if action in ['approve', 'reject']:
        # Calculate rental details for email
        duration = (req.to_date - req.from_date).days + 1
        total_cost = None
        if hasattr(req.equipment, 'rental_price') and req.equipment.rental_price:
            total_cost = req.equipment.rental_price * duration

        context = {
            'name': req.buyer.name,
            'equipment_name': req.equipment.name,
            'seller_name': req.equipment.seller.username,
            'seller_phone': req.equipment.seller.phone,
            'seller_email': req.equipment.seller.email,
            'request_type': req.request_type,
            'from_date': req.from_date,
            'to_date': req.to_date,
            'duration': duration,
            'total_cost': total_cost,
            'rental_price': getattr(req.equipment, 'rental_price', None),
        }

        if action == 'approve':
            req.status = 'approved'
            req.save()

            subject = 'Your Equipment Rental Request is Approved'
            template = 'admin/rent_approved.html'

            BuyerNotification.objects.create(
                buyer=req.buyer,
                equipment_request=req,
                message=f"Your rental request for '{req.equipment.name}' was accepted by {req.equipment.seller.username}. Please proceed to pay the deposit amount.",
                link=f"/buyer/pay-deposit/{req.id}/"
            )

        else:
            req.status = 'rejected'
            subject = 'Your Equipment Rental Request is Rejected'
            template = 'admin/rent_rejected.html'

            BuyerNotification.objects.create(
                buyer=req.buyer,
                equipment_request=req,
                message=f"Your rental request for '{req.equipment.name}' was rejected by {req.equipment.seller.username}."
            )

        # Send email notification
        try:
            from django.template.loader import render_to_string
            from django.core.mail import EmailMessage
            from django.conf import settings
            
            html_content = render_to_string(template, context)
            email = EmailMessage(
                subject,
                html_content,
                settings.EMAIL_HOST_USER,
                [req.buyer.email]
            )
            email.content_subtype = 'html'
            email.send()
        except Exception as e:
            print(f"Email sending failed: {e}")

        # Delete from DB if rejected
        if action == 'reject':
            req.delete()
            return redirect('rental_requests_view')

    # Handle equipment return and fine/refund computation
    if action == 'returned':
        # Ensure only the owner and valid state
        if req.status != 'approved' or not req.deposit_paid:
            messages.error(request, 'Return can be marked only after approval and deposit payment.')
            return redirect('rental_requests_view')

        if getattr(req, 'is_returned', False):
            messages.info(request, 'This request is already marked as returned.')
            return redirect('rental_requests_view')

        # Determine return date (today)
        return_date = timezone.now().date()
        # Late days calculation
        late_days = (return_date - req.to_date).days
        late_days = late_days if late_days > 0 else 0

        # Get deposit amount from Payment record (fallback to 5000 if absent)
        deposit_amount = Decimal('5000.00')
        try:
            payment = req.payment
            if payment and payment.amount:
                deposit_amount = payment.amount
        except Exception:
            pass

        # Per-day fine should be the equipment's rent per day (fallback to 200.00)
        try:
            rent_per_day = getattr(req.equipment, 'rent_price_per_day', None)
            if rent_per_day is not None:
                per_day_fine = Decimal(str(rent_per_day))
            else:
                per_day_fine = Decimal('200.00')
        except Exception:
            per_day_fine = Decimal('200.00')

        fine_amount = per_day_fine * late_days
        refund_amount = deposit_amount - fine_amount
        if refund_amount < Decimal('0'):
            refund_amount = Decimal('0.00')

        # Update request return fields
        req.is_returned = True
        req.returned_at = return_date
        req.fine_amount = fine_amount
        req.refund_amount = refund_amount
        req.status = 'returned'
        req.save()

        # Buyer notification disabled for returns; only email will be sent.

        # Send email to buyer about refund/fine
        try:
            from django.template.loader import render_to_string
            from django.core.mail import EmailMessage
            from django.conf import settings

            context = {
                'name': req.buyer.name,
                'equipment_name': req.equipment.name,
                'from_date': req.from_date,
                'to_date': req.to_date,
                'returned_at': return_date,
                'late_days': late_days,
                'per_day_fine': per_day_fine,
                'fine_amount': fine_amount,
                'deposit_amount': deposit_amount,
                'refund_amount': refund_amount,
                'seller_name': req.equipment.seller.username or 'Seller',
                'seller_email': req.equipment.seller.email,
                'seller_phone': req.equipment.seller.phone,
            }

            html_content = render_to_string('seller/deposit_refund.html', context)
            email = EmailMessage(
                'Deposit Refund Summary - KrishiRent',
                html_content,
                settings.EMAIL_HOST_USER,
                [req.buyer.email]
            )
            email.content_subtype = 'html'
            email.send()
        except Exception as e:
            print(f"Email sending failed (return): {e}")

        messages.success(request, 'Marked as returned. Refund/Fine email sent to buyer.')
        return redirect('rental_requests_view')

    return redirect('rental_requests_view')

# -------------------- UPDATE TO_DATE (Extend/Reduce) --------------------
@require_POST
@csrf_protect
def update_rental_to_date(request, request_id):
    """Allow seller to increase or decrease the to_date for a rental request.
    Constraints:
    - Seller must own the equipment for the request.
    - Request status must be 'approved' and deposit must be paid.
    - New to_date must be a valid date and not before from_date.
    """
    req = get_object_or_404(EquipmentRequest, id=request_id)

    # Ensure the request belongs to the logged-in seller
    seller_email = request.session.get('email')
    if not seller_email or req.equipment.seller.email != seller_email:
        messages.error(request, 'Unauthorized access.')
        return redirect('rental_requests_view')

    # Only allow update if approved and deposit paid
    if req.status != 'approved' or not req.deposit_paid:
        messages.error(request, 'To date can be updated only after approval and deposit payment.')
        return redirect('rental_requests_view')

    new_to_date_str = request.POST.get('to_date')
    if not new_to_date_str:
        messages.error(request, 'Please provide a valid to date.')
        return redirect('rental_requests_view')

    try:
        # Expecting format YYYY-MM-DD from HTML date input
        new_to_date = datetime.datetime.strptime(new_to_date_str, '%Y-%m-%d').date()
    except ValueError:
        messages.error(request, 'Invalid date format. Use YYYY-MM-DD.')
        return redirect('rental_requests_view')

    # Validate logical order
    if new_to_date < req.from_date:
        messages.error(request, 'To date cannot be earlier than from date.')
        return redirect('rental_requests_view')

    old_to_date = req.to_date
    if new_to_date == old_to_date:
        messages.info(request, 'No change detected in to date.')
        return redirect('rental_requests_view')

    # Update and notify buyer
    req.to_date = new_to_date
    req.save()

    try:
        BuyerNotification.objects.create(
            buyer=req.buyer,
            equipment_request=req,
            message=(
                f"Rental period updated for '{req.equipment.name}'. "
                f"New to date: {new_to_date.strftime('%Y-%m-%d')} (previously {old_to_date.strftime('%Y-%m-%d')})."
            ),
            is_popup_shown=True  # Do not show popup for date updates
        )
    except Exception as e:
        # Log but don't block UX
        print(f"Failed to create buyer notification: {e}")

    messages.success(request, 'To date updated successfully.')
    return redirect('rental_requests_view')

def booked_equipments_view(request):
    """Show all booked equipments for the logged-in seller.
    Includes:
    - Active bookings: approved and deposit paid
    - Returned bookings: status returned
    """
    seller_email = request.session.get('email')
    if not seller_email:
        return redirect('index')

    try:
        seller = Seller.objects.get(email=seller_email)
    except Seller.DoesNotExist:
        return redirect('index')

    qs = EquipmentRequest.objects.select_related(
        'buyer', 'equipment', 'equipment__seller'
    ).prefetch_related('equipment__images').filter(
        equipment__seller=seller
    )

    # Active (approved + deposit paid) or returned
    active_qs = qs.filter(status='approved', deposit_paid=True)
    returned_qs = qs.filter(status='returned')

    # Combine and order (fallback if timestamp not present)
    try:
        requests = (active_qs | returned_qs).order_by('-timestamp')
    except Exception:
        requests = (active_qs | returned_qs).order_by('-id')

    # Enhance with computed fields
    for req in requests:
        try:
            req.rental_duration = (req.to_date - req.from_date).days + 1
        except Exception:
            req.rental_duration = None
        # Show first image if available
        try:
            first_img = req.equipment.images.first()
            req.first_image_url = first_img.image.url if first_img and hasattr(first_img.image, 'url') else None
        except Exception:
            req.first_image_url = None

    summary = {
        'active': active_qs.count(),
        'returned': returned_qs.count(),
        'total': active_qs.count() + returned_qs.count(),
    }

    context = {
        'requests': requests,
        'seller': seller,
        'summary': summary,
    }

    return render(request, 'seller/booked_equipments.html', context)

def sold_equipments_view(request):
    """Show sold equipments (purchase payments) for the logged-in seller with buyer details.
    Includes all payment statuses for visibility; totals reflect only paid orders.
    """
    seller = None
    seller_id = request.session.get('seller_id')
    if seller_id:
        try:
            seller = Seller.objects.get(id=seller_id)
        except Seller.DoesNotExist:
            seller = None
    if not seller:
        seller_email = request.session.get('email')
        if not seller_email:
            return redirect('email_login')
        try:
            seller = Seller.objects.get(email=seller_email)
        except Seller.DoesNotExist:
            return redirect('email_login')

    # Gather seller equipment IDs for debugging
    try:
        seller_eq_ids = list(Equipment.objects.filter(seller=seller).values_list('id', flat=True))
    except Exception:
        seller_eq_ids = []

    # Only consider fully paid purchases as "sold"; link by seller directly
    sales = PurchasePayment.objects.select_related('buyer', 'equipment').filter(
        equipment__seller=seller,
        status__iexact='paid'
    ).order_by('-created_at')

    # Debug output to server logs to verify query results in detail
    try:
        total_pp = PurchasePayment.objects.count()
        pp_for_eq = PurchasePayment.objects.filter(equipment__seller=seller).count()
        # quick breakdown by status for this seller's equipments
        statuses_breakdown = (
            PurchasePayment.objects
            .filter(equipment__seller=seller)
            .values_list('status', flat=True)
        )
        from collections import Counter
        breakdown = Counter([(s or '').lower() for s in statuses_breakdown])
        print(f"[SoldEquipments] Seller: {seller.email} (id={seller.id})")
        print(f"[SoldEquipments] Seller equipment IDs: {seller_eq_ids}")
        print(f"[SoldEquipments] PurchasePayment total: {total_pp}, for seller eqs: {pp_for_eq}")
        print(f"[SoldEquipments] Status breakdown for seller eqs: {dict(breakdown)}")
        print(f"[SoldEquipments] Paid sales count returned: {sales.count()}")
        first = sales.first()
        if first:
            print(f"[SoldEquipments] First paid sale -> eq={first.equipment.id}:{first.equipment.name}, status={first.status}, amount={first.amount}, buyer={first.buyer.email}")
    except Exception as _e:
        print(f"[SoldEquipments][DebugError] {_e}")

    # Enrich for display
    paid_total = 0.0
    status_counts = {'paid': 0, 'created': 0, 'failed': 0}
    for s in sales:
        try:
            first_img = s.equipment.images.first()
            s.first_image_url = first_img.image.url if first_img and hasattr(first_img.image, 'url') else None
        except Exception:
            s.first_image_url = None
        # Totals and counts
        st = (s.status or '').lower()
        if st in status_counts:
            status_counts[st] += 1
        if st == 'paid' and s.amount is not None:
            try:
                paid_total += float(s.amount)
            except Exception:
                pass

    context = {
        'seller': seller,
        'sales': sales,
        'summary': {
            'count': sales.count(),
            'total_amount': paid_total,
            'status_counts': status_counts,
        }
    }

    return render(request, 'seller/sold_equipments.html', context)

def seller_complaints_reviews(request):
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return redirect('email_login')
    try:
        seller = Seller.objects.get(id=seller_id)
    except Seller.DoesNotExist:
        return redirect('email_login')
    reviews = ComplaintReview.objects.select_related('buyer', 'equipment').filter(
        equipment__seller=seller
    ).order_by('-created_at')
    return render(request, 'seller/complaints_reviews.html', {
        'seller': seller,
        'reviews': reviews,
    })

@csrf_exempt
def chatbot_view(request):
    """Enhanced chatbot view with better session management"""
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return JsonResponse({
            'response': 'Unauthorized. Please login to access the chatbot.',
            'redirect': True
        }, status=401)

    if request.method == 'POST':
        message = request.POST.get('message', '')
        
        # Log user interaction for analytics (optional)
        try:
            # You can add logging here if needed
            pass
        except Exception as e:
            print(f"Logging error: {e}")
        
        return process_chatbot_message(request, message)
    
    return JsonResponse({'response': 'Send a message via POST.'})

@csrf_exempt 
def upload_file(request):
    """Enhanced file upload with validation and error handling"""
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return JsonResponse({
            'response': 'Unauthorized. Please login to upload files.',
            'error': True
        }, status=401)

    if request.method == 'POST' and request.FILES:
        state = request.session.get('chat_state')
        data = request.session.get('equipment_data', {})
        fs = FileSystemStorage()

        uploaded_file = request.FILES['file']
        
        # Enhanced file validation
        max_file_size = 10 * 1024 * 1024  # 10MB
        if uploaded_file.size > max_file_size:
            return JsonResponse({
                'response': 'File too large. Please upload files smaller than 10MB.',
                'error': True
            })

        if state == 'ownership_proof':
            # Validate file type for ownership proof
            allowed_extensions = ['.pdf', '.jpg', '.jpeg', '.png', '.gif']
            file_extension = os.path.splitext(uploaded_file.name)[1].lower()
            
            if file_extension not in allowed_extensions:
                return JsonResponse({
                    'response': f'Invalid file type. Please upload PDF or image files only.',
                    'error': True
                })
            
            try:
                # Create directory if it doesn't exist
                proof_dir = 'equipment/proof_of_ownership'
                os.makedirs(os.path.join(fs.location, proof_dir), exist_ok=True)
                
                # Save file with timestamp to avoid conflicts
                import time
                timestamp = str(int(time.time()))
                filename = f"{timestamp}_{uploaded_file.name}"
                file_path = fs.save(os.path.join(proof_dir, filename), uploaded_file)
                
                data['ownership_proof'] = file_path
                request.session['equipment_data'] = data
                request.session['chat_state'] = 'equipment_images'
                
                return JsonResponse({
                    'response': '✅ Ownership proof uploaded successfully! Now upload equipment images (you can select multiple images at once).',
                    'file_path': file_path,
                    'next_step': 'equipment_images'
                })
            except Exception as e:
                return JsonResponse({
                    'response': f'❌ Error uploading ownership proof: {str(e)}',
                    'error': True
                })

        elif state == 'equipment_images':
            # Validate image files
            allowed_image_extensions = ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp']
            file_extension = os.path.splitext(uploaded_file.name)[1].lower()
            
            if file_extension not in allowed_image_extensions:
                return JsonResponse({
                    'response': f'Invalid image type. Please upload JPG, PNG, or GIF images only.',
                    'error': True
                })
            
            try:
                # Create directory if it doesn't exist
                folder = 'equipment/rent_and_sell'
                os.makedirs(os.path.join(fs.location, folder), exist_ok=True)
                
                # Save image with timestamp
                import time
                timestamp = str(int(time.time()))
                filename = f"{timestamp}_{uploaded_file.name}"
                image_path = fs.save(os.path.join(folder, filename), uploaded_file)
                
                # Initialize equipment_images list if not exists
                if 'equipment_images' not in data:
                    data['equipment_images'] = []
                
                data['equipment_images'].append(image_path)
                request.session['equipment_data'] = data
                
                total_images = len(data['equipment_images'])
                return JsonResponse({
                    'response': f'📸 Image uploaded successfully! Total: {total_images} image(s)',
                    'image_path': image_path,
                    'total_images': total_images
                })
            except Exception as e:
                return JsonResponse({
                    'response': f'❌ Error uploading image: {str(e)}',
                    'error': True
                })
        else:
            return JsonResponse({
                'response': '❌ Invalid upload state. Please restart the process.',
                'error': True
            })

    return JsonResponse({
        'response': '❌ No file uploaded or invalid request method.',
        'error': True
    })

def chat_interface(request):
    """Enhanced chat interface with better user experience"""
    seller_id = request.session.get('seller_id')
    if not seller_id:
        return redirect('email_login')

    # Get username with fallback chain
    username = request.session.get('username')
    
    if not username:
        try:
            seller = Seller.objects.get(id=seller_id)
            # Create a user-friendly username
            if seller.username:
                username = seller.username
            elif seller.first_name and seller.last_name:
                username = f"{seller.first_name} {seller.last_name}"
            elif seller.first_name:
                username = seller.first_name
            elif seller.email:
                username = seller.email.split('@')[0].title()
            else:
                username = "User"
            
            # Store in session for future use
            request.session['username'] = username
        except Seller.DoesNotExist:
            username = "User"

    # Get greeting based on time
    hour = datetime.datetime.now().hour
    if hour < 12:
        greeting = "Good Morning"
    elif hour < 17:
        greeting = "Good Afternoon"
    else:
        greeting = "Good Evening"

    # Check if user has ongoing registration
    ongoing_registration = False
    chat_state = request.session.get('chat_state', 'start')
    if chat_state not in ['start', 'ask_name']:
        ongoing_registration = True

    # Get user's equipment count for context
    try:
        seller = Seller.objects.get(id=seller_id)
        equipment_count = Equipment.objects.filter(seller=seller).count()
        pending_count = Equipment.objects.filter(seller=seller, is_approved=False).count()
    except:
        equipment_count = 0
        pending_count = 0

    context = {
        'username': username,
        'greeting': greeting,
        'ongoing_registration': ongoing_registration,
        'equipment_count': equipment_count,
        'pending_count': pending_count,
        'seller_id': seller_id
    }

    return render(request, 'seller/chatbot.html', context)

# Additional utility functions for enhanced functionality

def get_chat_analytics(request):
    """Get chat analytics for admin dashboard (optional)"""
    if not request.user.is_staff:
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    
    try:
        # You can implement analytics here
        analytics_data = {
            'total_chats': 0,
            'completed_registrations': 0,
            'abandoned_chats': 0,
            'common_issues': []
        }
        return JsonResponse(analytics_data)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

def export_chat_logs(request):
    """Export chat logs for analysis (optional)"""
    if not request.user.is_staff:
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    
    # Implement chat log export functionality if needed
    return JsonResponse({'message': 'Export functionality not implemented yet'})

def clear_abandoned_sessions(request):
    """Clear abandoned chat sessions (can be run as a cron job)"""
    if not request.user.is_staff:
        return JsonResponse({'error': 'Unauthorized'}, status=403)
    
    try:
        # Clear sessions older than 24 hours
        from django.contrib.sessions.models import Session
        from django.utils import timezone
        import datetime
        
        cutoff_time = timezone.now() - datetime.timedelta(hours=24)
        expired_sessions = Session.objects.filter(expire_date__lt=cutoff_time)
        
        cleared_count = 0
        for session in expired_sessions:
            session_data = session.get_decoded()
            if 'chat_state' in session_data and session_data['chat_state'] != 'start':
                # Attempt to cleanup any uploaded files referenced in session
                try:
                    cleanup_temp_uploads(session_data.get('equipment_data', {}))
                except Exception:
                    pass
                session.delete()
                cleared_count += 1
        
        return JsonResponse({
            'message': f'Cleared {cleared_count} abandoned chat sessions',
            'cleared_count': cleared_count
        })
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)