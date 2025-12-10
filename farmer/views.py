import string, random
from django.shortcuts import render, redirect
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils import timezone
from django.contrib import messages
from .models import Buyer
from datetime import timedelta
from django.contrib.auth import logout as auth_logout
from django.views.decorators.csrf import csrf_exempt
from holder.models import Equipment 
from django.http import HttpResponse
from django.views.decorators.http import require_http_methods
from django.conf import settings
from .models import EquipmentRequest,BuyerNotification, Payment,PurchaseRequest, PurchasePayment
from .models import ComplaintReview
from django.shortcuts import get_object_or_404, redirect
from datetime import datetime
from django.http import JsonResponse
from django.urls import reverse
import razorpay
from decimal import Decimal
import hmac
import hashlib
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.middleware.csrf import get_token
import os
import io
from django.http import FileResponse
from django.db.models import Q
from django.core.mail import EmailMessage
from reportlab.lib.utils import ImageReader

# PDF generation (ReportLab)
try:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import Table, TableStyle
except Exception:
    A4 = None
    canvas = None
    colors = None
    cm = 28.3465  # fallback approx px/cm
    Table = None
    TableStyle = None

# -------- Profile completeness helper --------
def is_buyer_profile_complete(buyer):
    """Return (bool, missing_fields_list) indicating if the buyer's profile is complete.
    Required: name, phone, address, aadhaar_number (12 digits), aadhaar_image.
    """
    missing = []
    if not (buyer.name and buyer.name.strip()):
        missing.append('name')
    if not (buyer.phone and str(buyer.phone).strip()):
        missing.append('phone')
    if not (buyer.address and buyer.address.strip()):
        missing.append('address')
    if not (buyer.aadhaar_number and str(buyer.aadhaar_number).isdigit() and len(str(buyer.aadhaar_number)) == 12):
        missing.append('aadhaar_number')
    if not getattr(buyer, 'aadhaar_image', None):
        missing.append('aadhaar_image')
    return (len(missing) == 0, missing)

def my_rentals(request):
    """Show the logged-in buyer's rentals that are approved and deposit paid,
    including those that have been returned.

    Filters: EquipmentRequest where
    - buyer = current session buyer
    - request_type = 'rent'
    - deposit_paid = True
    - status in ['approved', 'returned']
    """
    if not request.session.get('is_logged_in'):
        return redirect('login_request')

    email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=email).first()
    if not buyer:
        return redirect('login_request')

    rentals = (
        EquipmentRequest.objects
        .filter(
            buyer=buyer,
            request_type='rent',
            deposit_paid=True,
            status__in=['approved', 'returned']
        )
        .select_related('equipment', 'equipment__seller')
        .order_by('-timestamp')
    )

    return render(request, 'farmer/my_rentals.html', {
        'rentals': rentals,
        'buyer': buyer,
    })

def generate_alpha_otp(length=6):
    return ''.join(random.choices(string.ascii_letters, k=length))

def send_otp_email(email, otp):
    html_message = render_to_string('farmer/otp.html', {'otp': otp})
    send_mail(
        subject='Your KrishiRent OTP',
        message=f'Your OTP is: {otp}',
        from_email='your_email@gmail.com',
        recipient_list=[email],
        html_message=html_message,
        fail_silently=False,
    )

def login_request(request):
    if request.method == 'POST':
        email = request.POST.get('email')
        otp = generate_alpha_otp()

        buyer, created = Buyer.objects.get_or_create(email=email)
        buyer.otp = otp
        buyer.otp_created_at = timezone.now()
        buyer.save()

        send_otp_email(email, otp)

        request.session['email'] = email
        messages.success(request, 'OTP sent to your email.')
        return redirect('enter_otp')

    return render(request, 'farmer/login.html')


def enter_otp(request):
    email = request.session.get('email')
    if not email:
        return redirect('login_request')

    if request.method == 'POST':
        input_otp = request.POST.get('otp')
        try:
            buyer = Buyer.objects.get(email=email)
            if timezone.now() - buyer.otp_created_at > timedelta(minutes=5):
                messages.error(request, 'OTP expired. Please resend OTP.')
                return redirect('enter_otp')

            if buyer.otp == input_otp:
                request.session['is_logged_in'] = True
                request.session['user_email'] = email
                messages.success(request, 'Login successful!')
                return redirect('dashboard')
            else:
                messages.error(request, 'Invalid OTP.')
        except Buyer.DoesNotExist:
            messages.error(request, 'Email not found.')
    
    return render(request, 'farmer/verify_otp.html')


def request_otp(request):
    email = request.session.get('email')
    if not email:
        return redirect('login_request')

    try:
        buyer = Buyer.objects.get(email=email)
        new_otp = generate_alpha_otp()
        buyer.otp = new_otp
        buyer.otp_created_at = timezone.now()
        buyer.save()

        send_otp_email(email, new_otp)
        messages.success(request, 'A new OTP has been sent to your email.')
    except Buyer.DoesNotExist:
        messages.error(request, 'User not found.')

    return redirect('enter_otp')

def dashboard(request):
    if not request.session.get('is_logged_in'):
        if request.user.is_authenticated:
            email = request.user.email
            name = request.user.get_full_name()
            try:
                social = request.user.social_auth.get(provider='google-oauth2')
                profile_image = social.extra_data.get('picture')
            except:
                profile_image = None
            
            request.session['is_logged_in'] = True
            request.session['user_email'] = email
            request.session['last_login_time'] = str(timezone.now())  # Save last login timestamp
            
            buyer, _ = Buyer.objects.get_or_create(email=email)
            buyer.name = name
            buyer.profile_image = profile_image
            buyer.save()
        else:
            return redirect('login_request')
    
    email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=email).first()
    
    if not buyer:
        return redirect('login_request')
    
    # Get the most recent notification that hasn't been shown as popup yet
    # and is recent (within last 24 hours)
    recent_time = timezone.now() - timedelta(hours=24)
    new_popup_notification = BuyerNotification.objects.filter(
        buyer=buyer,
        is_popup_shown=False,
        created_at__gte=recent_time
    ).order_by('-created_at').first()
    
    # Mark as popup-shown immediately to prevent duplicate displays
    if new_popup_notification:
        new_popup_notification.is_popup_shown = True
        new_popup_notification.save()

    return render(request, 'farmer/dashboard.html', {
        'email': buyer.email,
        'name': buyer.name,
        'phone': buyer.phone,
        'address': buyer.address,
        'profile_image': buyer.profile_image,
        'new_popup_notification': new_popup_notification,  # Changed variable name
        'notifications': [],  # Keep empty for backwards compatibility if needed elsewhere
    })

    
@ensure_csrf_cookie
@require_http_methods(["POST"])
def mark_notification_popup_shown(request, notification_id):
    try:
        buyer = Buyer.objects.filter(email=request.session.get('user_email')).first()
        if not buyer:
            return JsonResponse({'status': 'error', 'message': 'User not found'})
            
        notification = BuyerNotification.objects.get(
            id=notification_id,
            buyer=buyer
        )
        notification.is_popup_shown = True
        notification.save()
        return JsonResponse({'status': 'success'})
    except BuyerNotification.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Notification not found'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)})

@ensure_csrf_cookie
def check_new_notifications(request):
    try:
        buyer = Buyer.objects.filter(email=request.session.get('user_email')).first()
        if not buyer:
            return JsonResponse({'has_new_notification': False})
        
        # Check for notifications that haven't been shown as popup
        recent_time = timezone.now() - timedelta(hours=24)
        new_notification = BuyerNotification.objects.filter(
            buyer=buyer,
            is_popup_shown=False,
            created_at__gte=recent_time
        ).order_by('-created_at').first()
        
        if new_notification:
            # Mark as shown immediately
            new_notification.is_popup_shown = True
            new_notification.save()
            
            return JsonResponse({
                'has_new_notification': True,
                'notification': {
                    'id': new_notification.id,
                    'message': new_notification.message,
                    'created_at': new_notification.created_at.isoformat(),
                    'equipment_request_id': new_notification.equipment_request.id if new_notification.equipment_request else None,
                    'equipment_request_status': new_notification.equipment_request.status if new_notification.equipment_request else None,
                }
            })
        
        return JsonResponse({'has_new_notification': False})
    except Exception as e:
        return JsonResponse({'has_new_notification': False, 'error': str(e)})

# Helper view to get CSRF token
@ensure_csrf_cookie
def get_csrf_token(request):
    return JsonResponse({'csrfToken': get_token(request)})


def profile(request):
    if not request.session.get('is_logged_in'):
        return redirect('login_request')
    
    email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=email).first()
    
    if not buyer:
        return redirect('dashboard')
    
    return render(request, 'farmer/profile.html', {
        'email': buyer.email,
        'phone': buyer.phone,
        'address': buyer.address,
        'profile_image': buyer.profile_image,
        'name': buyer.name,
        'aadhaar_number': buyer.aadhaar_number,
        'aadhaar_image': buyer.aadhaar_image,
    })

def update_address(request):
    if request.method == 'POST':
        email = request.session.get('user_email') or getattr(request.user, 'email', None)
        if email:
            buyer = Buyer.objects.filter(email=email).first()
            if buyer:
                try:
                    # Update existing fields only if provided
                    phone_val = request.POST.get('phone')
                    if phone_val is not None and phone_val.strip() != '':
                        buyer.phone = phone_val.strip()

                    addr_val = request.POST.get('address')
                    if addr_val is not None and addr_val.strip() != '':
                        buyer.address = addr_val.strip()
                    
                    # No longer accepting/storing latitude/longitude for buyer
                    
                    # Update Aadhaar number
                    aadhaar_number = request.POST.get('aadhaar_number')
                    aadhaar_number = (aadhaar_number.strip() if aadhaar_number else '')
                    if aadhaar_number:
                        # Validate Aadhaar number (12 digits)
                        if len(aadhaar_number) == 12 and aadhaar_number.isdigit():
                            buyer.aadhaar_number = aadhaar_number
                        else:
                            messages.error(request, 'Aadhaar number must be exactly 12 digits.')
                            return redirect('profile')
                    
                    # Handle Aadhaar image upload
                    if 'aadhaar_image' in request.FILES:
                        aadhaar_image = request.FILES['aadhaar_image']
                        
                        # Validate file type
                        allowed_extensions = ['.jpg', '.jpeg', '.png', '.pdf']
                        file_extension = os.path.splitext(aadhaar_image.name)[1].lower()
                        
                        if file_extension not in allowed_extensions:
                            messages.error(request, 'Only JPG, PNG, and PDF files are allowed for Aadhaar image.')
                            return redirect('profile')
                        
                        # Validate file size (max 5MB)
                        if aadhaar_image.size > 5 * 1024 * 1024:
                            messages.error(request, 'Aadhaar image file size should not exceed 5MB.')
                            return redirect('profile')
                        
                        # Delete old image if exists
                        if buyer.aadhaar_image:
                            old_image_path = buyer.aadhaar_image.path
                            if os.path.exists(old_image_path):
                                os.remove(old_image_path)
                        
                        # Save new image
                        buyer.aadhaar_image = aadhaar_image
                        buyer.aadhaar_uploaded_at = timezone.now()
                    
                    buyer.save()
                    messages.success(request, 'Profile updated successfully!')
                    
                except Exception as e:
                    messages.error(request, f'Error updating profile: {str(e)}')
                    
    return redirect('profile')

def logout_view(request):
    request.session.flush()
    auth_logout(request)
    return redirect('login_request')

def equipment_for_rent(request):
    """List rent-able equipment and annotate a computed 'is_booked' flag.

    An equipment is considered booked if there exists any active (pending/approved)
    rental request for it. When a rental is marked as
    returned, its status becomes 'returned' and it drops out of the active set,
    causing the equipment to be shown as available again automatically.
    """
    # Prefetch only active rental requests (pending/approved)
    from django.db.models import Prefetch
    active_req_prefetch = Prefetch(
        'equipmentrequest_set',
        queryset=EquipmentRequest.objects.filter(
            request_type='rent',
            status__in=['pending', 'approved']
        ).select_related('buyer'),
        to_attr='active_requests'
    )

    q = (request.GET.get('q') or '').strip()

    equipments = (
        Equipment.objects
        .filter(is_approved=True, is_for_rent=True)
        .select_related('seller')
        .prefetch_related('images', active_req_prefetch)
    )

    # Optional filter by equipment name or brand based on search query
    if q:
        from django.db.models import Q
        equipments = equipments.filter(Q(name__icontains=q) | Q(brand__icontains=q))

    # Compute is_booked for template usage
    for eq in equipments:
        active = getattr(eq, 'active_requests', [])
        eq.is_booked = bool(active)

    # If client provided coordinates, compute distance and order ascending by distance
    def _to_float(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    # Accept optional coordinates from GET params (do not store in session)
    user_lat = _to_float(request.GET.get('lat'))
    user_lng = _to_float(request.GET.get('lng'))

    if user_lat is not None and user_lng is not None:
        from math import radians, sin, cos, asin, sqrt

        def haversine(lat1, lon1, lat2, lon2):
            # Earth radius (km)
            R = 6371.0
            dlat = radians(lat2 - lat1)
            dlon = radians(lon2 - lon1)
            a = sin(dlat/2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon/2)**2
            c = 2 * asin(sqrt(a))
            return R * c

        eq_list = []
        for eq in equipments:
            s_lat = getattr(eq.seller, 'latitude', None)
            s_lng = getattr(eq.seller, 'longitude', None)
            dist = None
            if s_lat is not None and s_lng is not None:
                try:
                    dist = haversine(user_lat, user_lng, float(s_lat), float(s_lng))
                except Exception:
                    dist = None
            # attach for template display
            eq.distance_km = dist
            eq_list.append(eq)

        # Sort: available distances first ascending, then those without distance
        eq_list.sort(key=lambda e: (e.distance_km is None, e.distance_km if e.distance_km is not None else float('inf')))
        equipments = eq_list

    # Determine buyer profile completeness for front-end notice
    email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=email).first() if email else None
    if buyer:
        profile_complete, missing_fields = is_buyer_profile_complete(buyer)
    else:
        # If not logged in, don't block via front-end (backend will enforce on action)
        profile_complete, missing_fields = True, []

    return render(request, 'farmer/equipment_rent.html', {
        'equipments': equipments,
        'profile_complete': profile_complete,
        'missing_fields': missing_fields,
        'q': q,
    })


def equipment_detail(request, pk):
    # Prefetch active rental requests to compute booking status
    from django.db.models import Prefetch
    active_req_prefetch = Prefetch(
        'equipmentrequest_set',
        queryset=EquipmentRequest.objects.filter(
            request_type='rent',
            status__in=['pending', 'approved']
        ).select_related('buyer'),
        to_attr='active_requests'
    )

    equipment = (
        Equipment.objects
        .filter(pk=pk, is_approved=True)
        .prefetch_related('images', active_req_prefetch)
        .first()
    )
    if not equipment:
        equipment = get_object_or_404(Equipment, pk=pk, is_approved=True)

    # Compute is_booked similar to list view
    active = getattr(equipment, 'active_requests', [])
    is_booked = bool(active)

    # Compute distance from saved session coordinates (if available)
    def _to_float(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    distance_km = None
    user_lat = _to_float(request.session.get('user_lat'))
    user_lng = _to_float(request.session.get('user_lng'))
    seller = getattr(equipment, 'seller', None)
    seller_lat = _to_float(getattr(seller, 'latitude', None)) if seller else None
    seller_lng = _to_float(getattr(seller, 'longitude', None)) if seller else None

    if (
        user_lat is not None and user_lng is not None and
        seller_lat is not None and seller_lng is not None
    ):
        from math import radians, sin, cos, asin, sqrt
        R = 6371.0
        dlat = radians(seller_lat - user_lat)
        dlon = radians(seller_lng - user_lng)
        a = sin(dlat/2)**2 + cos(radians(user_lat)) * cos(radians(seller_lat)) * sin(dlon/2)**2
        c = 2 * asin(sqrt(a))
        distance_km = R * c

    images = equipment.images.all()
    return render(request, 'farmer/equipment_detail.html', {
        'equipment': equipment,
        'images': images,
        'is_booked': is_booked,
        'distance_km': distance_km,
    })



def request_equipment(request, equipment_id, request_type):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    
    if request.method != 'POST':
        if is_ajax:
            return JsonResponse({'success': False, 'message': 'Invalid request method.'})
        return redirect('equipment_for_rent' if request_type == 'rent' else 'equipment_for_purchase')

    equipment = get_object_or_404(Equipment, id=equipment_id)
    buyer_email = request.session.get('user_email')

    if not buyer_email:
        message = 'Please log in as a buyer to request equipment.'
        if is_ajax:
            return JsonResponse({'success': False, 'message': message})
        messages.error(request, message)
        return redirect('login_request')

    try:
        buyer = Buyer.objects.get(email=buyer_email)
    except Buyer.DoesNotExist:
        message = 'Invalid session. Buyer not found.'
        if is_ajax:
            return JsonResponse({'success': False, 'message': message})
        messages.error(request, message)
        return redirect('login_request')

    # Enforce profile completeness before any rent/buy action
    is_complete, missing = is_buyer_profile_complete(buyer)
    if not is_complete:
        message = 'Please complete your profile before proceeding: ' + ', '.join(missing)
        if is_ajax:
            return JsonResponse({'success': False, 'message': message, 'missing_fields': missing})
        messages.error(request, message)
        return redirect('profile')

    # If it's a purchase, redirect to Razorpay flow so that a PurchasePayment is created
    if request_type in ['buy', 'purchase']:
        if not equipment.is_for_purchase:
            message = 'This equipment is not available for purchase.'
            if is_ajax:
                return JsonResponse({'success': False, 'message': message})
            messages.error(request, message)
            return redirect(request.META.get('HTTP_REFERER', '/'))

        # Redirect to purchase payment initiation
        return redirect('initiate_purchase_payment', equipment_id=equipment.id)

    # Check if equipment is already requested by ANY user (including current user) 
    # and status is pending or approved (rental flow only)
    if request_type == 'rent':
        # For rent requests - check EquipmentRequest model
        existing_request = EquipmentRequest.objects.filter(
            equipment=equipment,
            request_type='rent',
            status__in=['pending', 'approved']
        ).first()
        
        # Check if current buyer already has any request (pending, approved, or rejected)
        buyer_existing_request = EquipmentRequest.objects.filter(
            equipment=equipment,
            buyer=buyer,
            request_type='rent'
        ).first()

    # If there's an existing rental request with pending/approved status
    if existing_request:
        if existing_request.buyer == buyer:
            message = 'You already have a pending request for this equipment.'
        else:
            message = 'This equipment is already requested by another user and is not available.'
        if is_ajax:
            return JsonResponse({'success': False, 'message': message})
        messages.error(request, message)
        return redirect(request.META.get('HTTP_REFERER', '/'))

    # Allow new requests if prior ones are completed/returned/rejected.
    # Block only if the CURRENT buyer already has an ACTIVE (pending/approved) request.
    if request_type == 'rent':
        my_active_req = EquipmentRequest.objects.filter(
            equipment=equipment,
            buyer=buyer,
            request_type='rent',
            status__in=['pending', 'approved']
        ).first()

    if my_active_req:
        message = 'You already have an active request for this equipment.'
        if is_ajax:
            return JsonResponse({'success': False, 'message': message})
        messages.error(request, message)
        return redirect(request.META.get('HTTP_REFERER', '/'))

    # If renting, validate dates
    from_date = None
    to_date = None
    if request_type == 'rent':
        from_date = request.POST.get('from_date')
        to_date = request.POST.get('to_date')

        if not from_date or not to_date:
            message = 'Please provide both from and to dates.'
            if is_ajax:
                return JsonResponse({'success': False, 'message': message})
            messages.error(request, message)
            return redirect(request.META.get('HTTP_REFERER', '/'))

        # Convert string dates to date objects for validation
        try:
            from datetime import datetime
            from_date_obj = datetime.strptime(from_date, '%Y-%m-%d').date()
            to_date_obj = datetime.strptime(to_date, '%Y-%m-%d').date()
            
            if to_date_obj < from_date_obj:
                message = 'End date cannot be before start date.'
                if is_ajax:
                    return JsonResponse({'success': False, 'message': message})
                messages.error(request, message)
                return redirect(request.META.get('HTTP_REFERER', '/'))
                
        except ValueError:
            message = 'Invalid date format.'
            if is_ajax:
                return JsonResponse({'success': False, 'message': message})
            messages.error(request, message)
            return redirect(request.META.get('HTTP_REFERER', '/'))

    try:
        # If buyer had a rejected request, delete it before creating new one (rental only)
        if request_type == 'rent' and buyer_existing_request and buyer_existing_request.status == 'rejected':
            buyer_existing_request.delete()

        # Create rental request
        equipment_request = EquipmentRequest.objects.create(
            buyer=buyer,
            equipment=equipment,
            request_type='rent',
            from_date=from_date,
            to_date=to_date,
            status='pending'
        )

        # Send email to seller for rental requests
        try:
            subject = f"{buyer.name or buyer.email} wants to rent equipment"
            email_context = {
                'buyer': buyer,
                'equipment': equipment,
                'request_type': 'rent',
                'from_date': from_date,
                'to_date': to_date,
                'timestamp': datetime.now(),
            }
            html_message = render_to_string('farmer/email_request.html', email_context)

            recipients = [equipment.seller.email]
            send_mail(
                subject,
                '',
                settings.DEFAULT_FROM_EMAIL,
                recipients,
                html_message=html_message,
                fail_silently=True
            )
        except Exception as e:
            print(f"Email sending failed: {e}")

        success_message = 'Your rental request has been submitted successfully! The seller will review and contact you soon.'
        if is_ajax:
            return JsonResponse({
                'success': True,
                'message': success_message,
                'request_id': equipment_request.id
            })
        else:
            messages.success(request, success_message)
            return redirect(request.META.get('HTTP_REFERER', '/'))

    except Exception as e:
        error_message = f'Failed to submit request: {str(e)}'
        print(f"Database error: {e}")
        if is_ajax:
            return JsonResponse({'success': False, 'message': error_message})
        messages.error(request, error_message)
        return redirect(request.META.get('HTTP_REFERER', '/'))

def equipment_for_sale_simple(request):
    buyer_email = request.session.get('user_email')
    buyer = None
    if buyer_email:
        try:
            buyer = Buyer.objects.get(email=buyer_email)
        except Buyer.DoesNotExist:
            buyer = None

    # Optional search query
    q = (request.GET.get('q') or '').strip()

    # Get all equipment for purchase with related data
    all_equipments = (
        Equipment.objects
        .filter(is_for_purchase=True)
        .select_related('seller')
        .prefetch_related('purchaserequest_set__buyer', 'images')
    )

    if q:
        all_equipments = all_equipments.filter(Q(name__icontains=q) | Q(brand__icontains=q))

    equipments_to_show = []

    for equipment in all_equipments:
        # Get all active (pending/approved) requests for this equipment
        active_requests = equipment.purchaserequest_set.filter(status__in=['pending', 'approved'])

        # Initialize flags
        equipment.requested_by_me = False
        equipment.is_booked = active_requests.exists()

        # Check if current buyer has requested this equipment
        if buyer:
            buyer_request = active_requests.filter(buyer=buyer).first()
            if buyer_request:
                equipment.requested_by_me = True

        # Show equipment if not booked or requested by current user
        if not equipment.is_booked or equipment.requested_by_me:
            equipments_to_show.append(equipment)

    # Distance calculation (optional)
    def _to_float(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    user_lat = _to_float(request.GET.get('lat'))
    user_lng = _to_float(request.GET.get('lng'))

    if user_lat is not None and user_lng is not None:
        from math import radians, sin, cos, asin, sqrt

        def haversine(lat1, lon1, lat2, lon2):
            R = 6371.0
            dlat = radians(lat2 - lat1)
            dlon = radians(lon2 - lon1)
            a = sin(dlat/2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon/2)**2
            c = 2 * asin(sqrt(a))
            return R * c

        for eq in equipments_to_show:
            s_lat = getattr(eq.seller, 'latitude', None)
            s_lng = getattr(eq.seller, 'longitude', None)
            eq.distance_km = None
            if s_lat is not None and s_lng is not None:
                try:
                    eq.distance_km = haversine(user_lat, user_lng, float(s_lat), float(s_lng))
                except Exception:
                    eq.distance_km = None

        equipments_to_show.sort(key=lambda e: (e.distance_km is None, e.distance_km if e.distance_km is not None else float('inf')))

    return render(request, 'farmer/equipment_purchase.html', {
        'equipments': equipments_to_show,
        'q': q,
    })

razorpay_client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))

def pay_deposit(request, request_id):
    req = get_object_or_404(
        EquipmentRequest,
        id=request_id,
        status="approved",
        deposit_paid=False
    )
    
    # Fixed deposit amount of 5000 INR
    deposit_amount = Decimal('5000.00')
    amount_in_paise = int(deposit_amount * 100)  # Razorpay expects amount in paise
    
    razorpay_order = razorpay_client.order.create({
        'amount': amount_in_paise,
        'currency': 'INR',
        'payment_capture': '1'
    })
    
    Payment.objects.create(
        equipment_request=req,
        razorpay_order_id=razorpay_order['id'],
        amount=deposit_amount,
        status="created"
    )
    
    # IMPORTANT: Print the callback URL for debugging
    callback_url = request.build_absolute_uri(f"/user/payment-success/{req.id}/")
    print(f"CALLBACK URL: {callback_url}")
    
    context = {
        'req': req,
        'order_id': razorpay_order['id'],
        'amount': deposit_amount,
        'razorpay_key': settings.RAZORPAY_KEY_ID,
        'currency': 'INR',
        'callback_url': callback_url
    }
    return render(request, 'farmer/payment.html', context)

# -------------------- Farmer Reviews/Complaints Chatbot --------------------

def _get_buyer(request):
    email = request.session.get('user_email')
    return Buyer.objects.filter(email=email).first() if email else None

def _eligible_equipments_for_buyer(buyer):
    rent_eq_ids = (
        EquipmentRequest.objects
        .filter(buyer=buyer, deposit_paid=True, status__in=['approved', 'returned'])
        .values_list('equipment_id', flat=True)
    )
    purchase_eq_ids = (
        PurchasePayment.objects
        .filter(buyer=buyer, status__iexact='paid')
        .values_list('equipment_id', flat=True)
    )
    return rent_eq_ids, purchase_eq_ids

def farmer_reviews_chat(request):
    if not request.session.get('is_logged_in'):
        return redirect('login_request')
    buyer = _get_buyer(request)
    if not buyer:
        return redirect('login_request')
    return render(request, 'farmer/chatbot_reviews.html', { 'buyer': buyer })

@csrf_exempt
def farmer_reviews_chat_api(request):
    if request.method != 'POST':
        return JsonResponse({'response': 'Send a message via POST.'})
    if not request.session.get('is_logged_in'):
        return JsonResponse({'response': 'Unauthorized. Please login.'}, status=401)
    buyer = _get_buyer(request)
    if not buyer:
        return JsonResponse({'response': 'Unauthorized. Please login.'}, status=401)

    message = (request.POST.get('message') or '').strip()
    # Namespace session keys by buyer to avoid cross-user leakage in shared browser sessions
    state_key = f'rev_state_{buyer.id}'
    data_key = f'rev_data_{buyer.id}'
    if state_key not in request.session:
        request.session[state_key] = 'start'
        request.session[data_key] = {}
    state = request.session[state_key]
    data = request.session[data_key]

    # --------- Lightweight NLP helpers ---------
    def _norm(s: str) -> str:
        return ''.join(ch for ch in s.lower().strip() if ch.isalnum() or ch.isspace())

    def _is_greeting(s: str) -> bool:
        n = _norm(s)
        greetings = {
            'hi','hii','hiii','hello','helo','hlo','hey','heyy','yo','hola','namaste','namaskar','namastey','wassup','goodmorning','goodafternoon','goodevening','gm','ga','ge','morning','evening','afternoon','salaam','salam'
        }
        return any(tok in greetings for tok in n.split()) or n in greetings

    def _is_thanks(s: str) -> bool:
        n = _norm(s)
        thankyous = {
            'thanks','thankyou','thanku','thx','tnx','ty','tysm','thankss','thank','thanksyou','dhanyavad','shukriya','bahutdhanyavad','bahutshukriya'
        }
        return any(tok in thankyous for tok in n.split()) or n in thankyous

    def _is_ack(s: str) -> bool:
        n = _norm(s)
        acks = {'ok','okay','kk','k','okk','okkk','fine','good','great','cool','sure','yup','yah','haan','thik','theek','thikha','thikhai'}
        return any(tok in acks for tok in n.split()) or n in acks

    def _is_yes(s: str) -> bool:
        n = _norm(s)
        yes_set = {
            'yes','y','yeah','yep','ya','sure','confirm','agree','haan','ha','han','h','bilkul','ji','haa','haanji'
        }
        return any(tok in yes_set for tok in n.split()) or n in yes_set

    def _is_no(s: str) -> bool:
        n = _norm(s)
        no_set = {
            'no','n','nope','nah','abort','back','cancel','radd','nirast','mat','nahi','na'
        }
        return any(tok in no_set for tok in n.split()) or n in no_set

    def _prompt_for_state(cur_state: str) -> str:
        prompts = {
            'start': 'Type "review" or "complaint" to begin.',
            'ask_kind': 'Would you like to submit a "review" or a "complaint"?',
            'ask_origin': 'Is this about a "rent" or a "purchase"?',
            'ask_equipment': 'Please reply with the number corresponding to your equipment from the list.',
            'ask_rating': 'Please provide a rating from 1 to 5 (or type "skip").',
            'ask_message': 'Please write your message with a few words of detail.',
        }
        return prompts.get(cur_state, 'Type "review" or "complaint" to begin.')

    # Smalltalk handling that does not advance or reset state
    if _is_greeting(message) and state not in ('cancel_list','cancel_confirm'):
        greet = 'Hello! '
        return JsonResponse({'response': f"{greet}{_prompt_for_state(state)}"})
    if _is_thanks(message) and state not in ('cancel_list','cancel_confirm'):
        return JsonResponse({'response': f"You're welcome! {_prompt_for_state(state)}"})
    if _is_ack(message) and state not in ('cancel_list','cancel_confirm'):
        return JsonResponse({'response': _prompt_for_state(state)})

    # Help and restart intents
    msg_norm = _norm(message)
    # --- New global chat commands (available from any state) ---
    # Download receipts: rental deposit receipts
    if (
        'receipt' in msg_norm and ('rent' in msg_norm or 'deposit' in msg_norm or 'rental' in msg_norm)
    ) or msg_norm in {'rentalreceipt','depositreceipt','downloadrentalreceipt','downloaddeposit'}:
        reqs = (
            EquipmentRequest.objects
            .filter(buyer=buyer, request_type='rent', deposit_paid=True, status__in=['approved','returned'])
            .select_related('equipment')
            .order_by('-timestamp')[:10]
        )
        if not reqs:
            return JsonResponse({'response': 'No rental receipts available yet.'})
        lines = []
        base = request.build_absolute_uri('/')[:-1]
        for r in reqs:
            url = base + reverse('download_deposit_receipt', args=[r.id])
            lines.append(f"• [{r.id}] {r.equipment.name} — deposit receipt: {url}")
        return JsonResponse({'response': 'Rental deposit receipts:\n' + '\n'.join(lines)})

    # Download receipts: purchase receipts
    if (
        'receipt' in msg_norm and ('purchase' in msg_norm or 'buy' in msg_norm or 'order' in msg_norm)
    ) or msg_norm in {'purchasereceipt','ordersreceipt','downloadpurchasereceipt'}:
        pays = (
            PurchasePayment.objects
            .filter(buyer=buyer, status__iexact='paid')
            .select_related('equipment')
            .order_by('-created_at')[:10]
        )
        if not pays:
            return JsonResponse({'response': 'No purchase receipts available yet.'})
        lines = []
        base = request.build_absolute_uri('/')[:-1]
        for p in pays:
            url = base + reverse('download_purchase_receipt', args=[p.id])
            lines.append(f"• [{p.id}] {p.equipment.name} — purchase receipt: {url}")
        return JsonResponse({'response': 'Purchase receipts:\n' + '\n'.join(lines)})
    # View my rentals (approved/returned with deposit paid)
    if (
        msg_norm in { 'myrentals', 'myrented', 'viewrentals', 'rented', 'rentedlist', 'renteditems', 'rentequipments' }
        or ('rented' in msg_norm and 'my' in msg_norm)
        or ('rentals' in msg_norm and ('my' in msg_norm or 'view' in msg_norm))
        or ('kiraye' in msg_norm or 'kiraya' in msg_norm or 'rent pe' in msg_norm)
    ):
        rentals = (
            EquipmentRequest.objects
            .filter(buyer=buyer, request_type='rent', deposit_paid=True, status__in=['approved','returned'])
            .select_related('equipment')
            .order_by('-timestamp')[:20]
        )
        if not rentals:
            return JsonResponse({'response': 'You have no active or returned rentals.'})
        lines = []
        for r in rentals:
            try:
                period = f"{r.from_date} → {r.to_date}"
            except Exception:
                period = ""
            lines.append(f"• {r.equipment.name} ({r.equipment.brand}) — status: {r.status}{' — ' + period if period else ''}")
        return JsonResponse({'response': 'Your rentals:\n' + '\n'.join(lines)})

    # View my purchases (paid)
    if (
        msg_norm in { 'mypurchases', 'bought', 'purchased', 'myorders', 'buyequipments', 'purchases' }
        or ('purchase' in msg_norm and ('my' in msg_norm or 'orders' in msg_norm))
        or ('bought' in msg_norm and 'my' in msg_norm)
        or ('kharida' in msg_norm or 'kharidi' in msg_norm or 'khareedi' in msg_norm or 'mera kharida' in msg_norm)
    ):
        paid = (
            PurchasePayment.objects
            .filter(buyer=buyer, status__iexact='paid')
            .select_related('equipment')
            .order_by('-created_at')[:20]
        )
        if not paid:
            return JsonResponse({'response': 'You have no completed purchases.'})
        lines = [f"• {p.equipment.name} ({p.equipment.brand}) — amount: ₹{p.amount}" for p in paid]
        return JsonResponse({'response': 'Your purchases:\n' + '\n'.join(lines)})

    # Track status of my rental requests (any state)
    if (
        msg_norm in { 'status', 'requeststatus', 'myrequests', 'requests', 'track', 'trackstatus' }
        or ('status' in msg_norm and ('request' in msg_norm or 'rent' in msg_norm))
        or ('track' in msg_norm and ('request' in msg_norm or 'rent' in msg_norm))
        or ('haalat' in msg_norm or 'stithi' in msg_norm or 'pata' in msg_norm)
    ):
        reqs = (
            EquipmentRequest.objects
            .filter(buyer=buyer, request_type='rent')
            .select_related('equipment')
            .order_by('-timestamp')[:20]
        )
        if not reqs:
            return JsonResponse({'response': 'You have no rental requests yet.'})
        def _label(r):
            try:
                return f"• [{r.id}] {r.equipment.name} — {r.status} (from {r.from_date} to {r.to_date})"
            except Exception:
                return f"• [{r.id}] {getattr(r.equipment,'name','Equipment')} — {r.status}"
        return JsonResponse({'response': 'Your rental requests:\n' + '\n'.join(_label(r) for r in reqs)})

    # Global: start review/complaint from anywhere
    if msg_norm in {'review','rate','rating','feedback','rev','samiksha','reviewdalo','ratekaro'}:
        data['kind'] = 'review'
        request.session[data_key] = data
        request.session[state_key] = 'ask_origin'
        return JsonResponse({'response': 'Is this about a "rent" or a "purchase"?'})
    if msg_norm in {'complaint','issue','problem','report','complain','bad','shikayat','shikaayat','complaintdalo'}:
        data['kind'] = 'complaint'
        request.session[data_key] = data
        request.session[state_key] = 'ask_origin'
        return JsonResponse({'response': 'Is this about a "rent" or a "purchase"?'})

    # Direct cancel by ID: e.g., "cancel 68" or "cancel request 68"
    if ('cancel' in msg_norm and any(ch.isdigit() for ch in msg_norm)):
        import re
        m = re.search(r'(\d+)', msg_norm)
        if m:
            req_id_try = int(m.group(1))
            try:
                req = EquipmentRequest.objects.get(id=req_id_try, buyer=buyer, request_type='rent')
                if req.status == 'pending' and not req.deposit_paid:
                    req.delete()
                    request.session[state_key] = 'start'
                    request.session[data_key] = {}
                    return JsonResponse({'response': f'✅ Request {req_id_try} has been cancelled and removed.'})
                else:
                    return JsonResponse({'response': 'This request can no longer be cancelled.'})
            except EquipmentRequest.DoesNotExist:
                return JsonResponse({'response': 'Request not found for cancellation.'})

    # Cancel a pending rent request (only if not deposit paid and status pending)
    if (
        ('cancel' in msg_norm and 'request' in msg_norm)
        or msg_norm in { 'cancelrentrequest', 'cancelrequest' }
        or ('radd' in msg_norm and 'request' in msg_norm)
        or ('nirast' in msg_norm and 'request' in msg_norm)
        or ('mitao' in msg_norm and 'request' in msg_norm)
    ):
        cancellable = (
            EquipmentRequest.objects
            .filter(buyer=buyer, request_type='rent', status='pending', deposit_paid=False)
            .select_related('equipment')
            .order_by('-timestamp')[:20]
        )
        if not cancellable:
            return JsonResponse({'response': 'No pending rent requests to cancel.'})
        # Build numbered list and store mapping in session
        options = []
        lines = []
        for i, r in enumerate(cancellable, start=1):
            options.append(r.id)
            lines.append(f"{i}. [{r.id}] {r.equipment.name} — from {r.from_date} to {r.to_date}")
        data['cancel_options'] = options
        request.session[state_key] = 'cancel_list'
        request.session[data_key] = data
        return JsonResponse({'response': 'Select the request to cancel by number:\n' + '\n'.join(lines)})
    if msg_norm in {'help','whatcanido','howtouse','instructions','guide'}:
        return JsonResponse({'response': _prompt_for_state(state)})
    if msg_norm in {'restart','startover','beginagain','reset'}:
        request.session[state_key] = 'start'
        request.session[data_key] = {}
        return JsonResponse({'response': 'Starting over. Would you like to submit a "review" or a "complaint"?'})

    if message.lower() in ['cancel', 'stop', 'quit', 'exit']:
        request.session[state_key] = 'start'
        request.session[data_key] = {}
        return JsonResponse({'response': '❌ Process cancelled. Type "review" or "complaint" to start again.'})

    # Start
    if state == 'start':
        request.session[state_key] = 'ask_kind'
        return JsonResponse({'response': 'Would you like to submit a "review" or a "complaint"?'} )

    # ---- New cancel flow states ----
    if state == 'cancel_list':
        # Expect a number corresponding to cancel_options
        options = data.get('cancel_options') or []
        sel = None
        try:
            idx = int(message) - 1
            if 0 <= idx < len(options):
                sel = options[idx]
        except Exception:
            pass
        if sel is None:
            return JsonResponse({'response': 'Please select a valid number from the list to cancel.'})
        data['cancel_req_id'] = sel
        request.session[data_key] = data
        request.session[state_key] = 'cancel_confirm'
        return JsonResponse({'response': f'Are you sure you want to cancel request ID {sel}? Type "yes" to confirm or "no" to abort.'})

    if state == 'cancel_confirm':
        if _is_no(message):
            request.session[state_key] = 'start'
            request.session[data_key] = {}
            return JsonResponse({'response': 'Cancellation aborted.'})
        if _is_yes(message):
            req_id = data.get('cancel_req_id')
            if not req_id:
                request.session[state_key] = 'start'
                request.session[data_key] = {}
                return JsonResponse({'response': 'Could not find the selected request. Please try again.'})
            # Validate ownership and cancellable state, then delete
            try:
                req = EquipmentRequest.objects.get(id=req_id, buyer=buyer, request_type='rent')
                if req.status != 'pending' or req.deposit_paid:
                    request.session[state_key] = 'start'
                    request.session[data_key] = {}
                    return JsonResponse({'response': 'This request can no longer be cancelled.'})
                # Hard delete the request; related Payment/Notifications are set to cascade in models
                req.delete()
                request.session[state_key] = 'start'
                request.session[data_key] = {}
                return JsonResponse({'response': f'✅ Request {req_id} has been cancelled and removed.'})
            except EquipmentRequest.DoesNotExist:
                request.session[state_key] = 'start'
                request.session[data_key] = {}
                return JsonResponse({'response': 'Request not found.'})
        return JsonResponse({'response': 'Please reply with "yes" to confirm or "no" to abort.'})

    # Kind
    if state == 'ask_kind':
        lower = message.lower().strip()
        # synonyms mapping
        if lower in ['review', 'rate', 'rating', 'feedback', 'rev', 'samiksha', 'reviewdalo', 'ratekaro']:
            data['kind'] = 'review'
        elif lower in ['complaint', 'issue', 'problem', 'report', 'complain', 'bad', 'shikayat', 'shikaayat', 'complaintdalo']:
            data['kind'] = 'complaint'
        else:
            return JsonResponse({'response': 'Please type "review" or "complaint".'})
        request.session[state_key] = 'ask_origin'
        return JsonResponse({'response': 'Is this about a "rent" or a "purchase"?'} )

    # Origin
    if state == 'ask_origin':
        lower = message.lower().strip()
        if lower in ['rent','rental','rented','renting','kiraye','kiraya','rent pe']:
            data['origin'] = 'rent'
        elif lower in ['purchase','buy','bought','purchasee','purchased','kharid','kharida','kharidi','khareed']:
            data['origin'] = 'purchase'
        else:
            return JsonResponse({'response': 'Please type "rent" or "purchase".'})
        # list eligible equipments
        rent_ids, purchase_ids = _eligible_equipments_for_buyer(buyer)
        from holder.models import Equipment
        if lower == 'rent':
            eqs = Equipment.objects.filter(id__in=rent_ids)
        else:
            eqs = Equipment.objects.filter(id__in=purchase_ids)
        eqs = list(eqs[:20])
        if not eqs:
            return JsonResponse({'response': 'No eligible equipment found for this category.'})
        # build simple numbered list and expect number
        listing = '\n'.join([f"{idx+1}. {e.name} ({e.brand}) [ID:{e.id}]" for idx,e in enumerate(eqs)])
        data['equip_options'] = [e.id for e in eqs]
        # store metadata for fuzzy selection
        data['equip_meta'] = [
            {
                'id': e.id,
                'name': (e.name or ''),
                'brand': (e.brand or ''),
                'norm': _norm(f"{e.name} {e.brand} {e.id}")
            } for e in eqs
        ]
        request.session[state_key] = 'ask_equipment'
        return JsonResponse({'response': f'Select the equipment by number:\n{listing}'} )

    # Equipment selection
    if state == 'ask_equipment':
        options = data.get('equip_options') or []
        meta = data.get('equip_meta') or []
        # Accept: list number, exact ID, or fuzzy name/brand substring
        sel_id = None
        # 1) number from list
        try:
            idx = int(message) - 1
            if 0 <= idx < len(options):
                sel_id = options[idx]
        except Exception:
            pass
        # 2) explicit equipment ID in message
        if sel_id is None:
            try:
                possible_id = int(message)
                if possible_id in options:
                    sel_id = possible_id
            except Exception:
                pass
        # 3) fuzzy match by substring
        if sel_id is None and meta:
            q = _norm(message)
            # find first whose norm contains all query tokens
            tokens = [t for t in q.split() if t]
            for m in meta:
                if all(t in m.get('norm','') for t in tokens):
                    sel_id = m['id']
                    break
        if sel_id is None:
            return JsonResponse({'response': 'Please select by number from the list, paste the equipment ID, or type part of the name/brand.'})
        data['equipment_id'] = sel_id
        # ask rating if review
        if data.get('kind') == 'review':
            request.session[state_key] = 'ask_rating'
            return JsonResponse({'response': 'Please provide a rating from 1 to 5 (or type "skip").'})
        else:
            request.session[state_key] = 'ask_message'
            return JsonResponse({'response': 'Please describe your complaint in a sentence or two.'})

    # Rating
    if state == 'ask_rating':
        lower = message.lower().strip()
        rating = None
        if lower != 'skip':
            words_to_num = {
                'one':1,'two':2,'three':3,'four':4,'five':5,
                'ek':1,'do':2,'teen':3,'char':4,'paanch':5,
                'poor':1,'bad':2,'ok':3,'okay':3,'average':3,
                'good':4,'great':5,'excellent':5,'awesome':5,
                'achha':4,'bahutachha':5,'bura':2,'bekar':1,'utkrisht':5
            }
            # formats like 4/5
            if '/' in lower:
                try:
                    part = lower.split('/')[0]
                    rating = int(part)
                except Exception:
                    rating = None
            if rating is None and lower in words_to_num:
                rating = words_to_num[lower]
            if rating is None:
                try:
                    rating = int(lower)
                except Exception:
                    rating = None
            if rating is None or rating < 1 or rating > 5:
                return JsonResponse({'response': 'Please provide a rating 1-5 (you can also say words like "good" or "excellent"), or type "skip".'})
        data['rating'] = rating
        request.session[state_key] = 'ask_message'
        return JsonResponse({'response': 'Please write your review message.'})

    # Message and Save
    if state == 'ask_message':
        msg = message
        if len(msg) < 5:
            return JsonResponse({'response': 'Please provide a bit more detail.'})
        try:
            from holder.models import Equipment
            equipment = Equipment.objects.get(id=data['equipment_id'])
            ComplaintReview.objects.create(
                buyer=buyer,
                equipment=equipment,
                kind=data.get('kind'),
                origin=data.get('origin'),
                rating=data.get('rating'),
                message=msg,
            )
            request.session[state_key] = 'start'
            request.session[data_key] = {}
            return JsonResponse({'response': '✅ Thank you! Your feedback has been recorded.'})
        except Exception as e:
            return JsonResponse({'response': f'Failed to save: {str(e)}'})

    # Fallback
    request.session[state_key] = 'start'
    request.session[data_key] = {}
    return JsonResponse({'response': 'Type "review" or "complaint" to begin.'})

def initiate_purchase_payment(request, equipment_id):
    """Start a Razorpay order for purchasing equipment. Amount comes from Equipment.purchase_price."""
    if not request.session.get('is_logged_in'):
        return redirect('login_request')

    buyer_email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=buyer_email).first()
    if not buyer:
        return redirect('login_request')

    # Block purchase flow if profile incomplete
    is_complete, missing = is_buyer_profile_complete(buyer)
    if not is_complete:
        messages.error(request, 'Please complete your profile before purchasing: ' + ', '.join(missing))
        return redirect('profile')

    equipment = get_object_or_404(Equipment, id=equipment_id, is_approved=True)
    if not equipment.is_for_purchase:
        messages.error(request, 'This equipment is no longer available for purchase.')
        return redirect('equipment_detail', pk=equipment_id)

    if not equipment.purchase_price:
        messages.error(request, 'Purchase amount not configured for this equipment.')
        return redirect('equipment_detail', pk=equipment_id)

    amount = Decimal(equipment.purchase_price)
    amount_in_paise = int(amount * 100)

    razorpay_order = razorpay_client.order.create({
        'amount': amount_in_paise,
        'currency': 'INR',
        'payment_capture': '1'
    })

    # Create or update a PurchasePayment linked to this buyer/equipment
    PurchasePayment.objects.update_or_create(
        buyer=buyer,
        equipment=equipment,
        defaults={
            'razorpay_order_id': razorpay_order['id'],
            'amount': amount,
            'status': 'created',
        }
    )

    callback_url = request.build_absolute_uri(f"/user/purchase/payment-success/{equipment.id}/")

    context = {
        'equipment': equipment,
        'order_id': razorpay_order['id'],
        'amount': amount,
        'razorpay_key': settings.RAZORPAY_KEY_ID,
        'currency': 'INR',
        'callback_url': callback_url,
        'buyer': buyer,
        'purpose': 'purchase',
    }
    return render(request, 'farmer/purchase_payment.html', context)

@csrf_exempt
def purchase_payment_success(request, equipment_id):
    """Handle Razorpay success callback for purchases and mark equipment as purchased."""
    # Accept both GET (our template redirect) and POST
    if request.method == 'POST':
        payment_id = request.POST.get('razorpay_payment_id')
        order_id = request.POST.get('razorpay_order_id')
        signature = request.POST.get('razorpay_signature')
    else:
        payment_id = request.GET.get('razorpay_payment_id')
        order_id = request.GET.get('razorpay_order_id')
        signature = request.GET.get('razorpay_signature')

    if not order_id or not payment_id or not signature:
        return HttpResponse('Missing payment details.', status=400)

    pp = PurchasePayment.objects.filter(razorpay_order_id=order_id).select_related('equipment', 'buyer').first()
    if not pp:
        return HttpResponse('PurchasePayment not found.', status=404)

    try:
        seller_email_dbg = getattr(pp.equipment.seller, 'email', None)
        print(f"[PurchaseSuccess] order_id={order_id}, payment_id={payment_id}, pp_id={pp.id}, equipment_id={pp.equipment.id}, seller={seller_email_dbg}, buyer={pp.buyer.email}")
    except Exception as _e:
        print(f"[PurchaseSuccess][DebugError] {_e}")

    # Verify signature
    try:
        message = f"{order_id}|{payment_id}".encode('utf-8')
        secret = settings.RAZORPAY_KEY_SECRET.encode('utf-8')
        expected = hmac.new(secret, msg=message, digestmod=hashlib.sha256).hexdigest()
        if expected != signature:
            pp.status = 'failed'
            pp.save(update_fields=['status'])
            return HttpResponse('Signature verification failed.', status=400)
    except Exception as e:
        return HttpResponse(f'Signature verification error: {str(e)}', status=400)

    # Mark as paid and attach payment id
    pp.status = 'paid'
    pp.razorpay_payment_id = payment_id
    pp.save(update_fields=['status', 'razorpay_payment_id'])

    # Mark equipment as purchased
    eq = pp.equipment
    if eq.is_for_purchase:
        eq.is_for_purchase = False
        try:
            eq.purchase_date = timezone.now().date()
        except Exception:
            eq.purchase_date = datetime.now().date()
        eq.save()

    # Optional: email notifications can be added similar to rental
    # Render a dedicated success page with actions
    return render(request, 'farmer/purchase_success.html', {
        'pp': pp,
        'equipment': eq,
    })

def download_purchase_receipt(request, payment_id):
    """Allow the buyer to download their purchase receipt PDF."""
    try:
        pp = PurchasePayment.objects.select_related('equipment', 'buyer').get(id=payment_id)
    except PurchasePayment.DoesNotExist:
        return HttpResponse('Receipt not found.', status=404)

    # Auth: ensure current session is the buyer who paid
    buyer_email = request.session.get('user_email')
    if not buyer_email or pp.buyer.email != buyer_email:
        return redirect('login_request')

    # Serve from disk if exists; otherwise build
    receipt_dir = os.path.join(settings.MEDIA_ROOT, 'receipts')
    os.makedirs(receipt_dir, exist_ok=True)
    receipt_path = os.path.join(receipt_dir, f'purchase_receipt_{pp.id}.pdf')

    if os.path.exists(receipt_path):
        return FileResponse(open(receipt_path, 'rb'), as_attachment=True, filename=f'PurchaseReceipt_{pp.id}.pdf')

    pdf_buffer = _build_purchase_receipt_pdf(pp)
    if not pdf_buffer:
        return HttpResponse('Receipt not available.', status=404)

    # Also persist a copy to disk
    with open(receipt_path, 'wb') as f:
        f.write(pdf_buffer.getvalue())

    # Return the in-memory buffer
    pdf_buffer.seek(0)
    return FileResponse(pdf_buffer, as_attachment=True, filename=f'PurchaseReceipt_{pp.id}.pdf')

def _build_purchase_receipt_pdf(pp):
    """Generate a PDF bytes buffer for the purchase receipt using ReportLab with the same styling as deposit receipts."""
    if not canvas or not A4:
        return None  # ReportLab not available

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    # Colors (match deposit styling)
    ORANGE = colors.Color(1, 0.6, 0)  # approx #FF9800
    LIGHT_ORANGE = colors.Color(1, 0.73, 0.29)

    # Watermark
    c.saveState()
    try:
        if hasattr(c, 'setFillAlpha'):
            c.setFillAlpha(0.07)
    except Exception:
        pass

    # Load watermark image
    watermark_image_path = 'media/logo.png'  # Make sure this is the correct relative path
    image = ImageReader(watermark_image_path)

    # Set fixed width and height for small logo
    image_width = 400  # in points (around 2 inches)
    image_height = 400

    # Center the image
    x = (width - image_width) / 2
    y = (height - image_height) / 2

    # Draw the image without rotation
    c.drawImage(image, x, y, width=image_width, height=image_height, mask='auto')

    c.restoreState()


    # Helper: wrap and draw text within max width. Returns number of lines drawn.
    def draw_wrapped(text, x, y_top, max_width, font_name="Helvetica", font_size=10, leading=0.42*cm):
        text = "" if text is None else str(text)
        if not text:
            return 0
        c.setFont(font_name, font_size)
        words = text.split()
        lines = []
        line = ""
        for w in words:
            test = (line + " " + w).strip()
            if c.stringWidth(test, font_name, font_size) <= max_width:
                line = test
            else:
                if line:
                    lines.append(line)
                line = w
        if line:
            lines.append(line)
        for i, ln in enumerate(lines):
            c.drawString(x, y_top - i*leading, ln)
        return len(lines)

    # Header bar
    c.setFillColor(ORANGE)
    c.rect(0, height - 1.6*cm, width, 1.6*cm, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(1.5*cm, height - 1.1*cm, "KrishiRent - Purchase Receipt")

    y = height - 2.2*cm

    # Receipt meta box
    c.setFillColorRGB(1,1,1)
    c.setStrokeColor(LIGHT_ORANGE)
    c.setLineWidth(1)
    c.roundRect(1.5*cm, y - 3.2*cm, width - 3*cm, 3.0*cm, 8, stroke=1, fill=0)
    c.setFont("Helvetica", 10)
    c.setFillColorRGB(0.1,0.1,0.1)

    left_x = 2.0*cm
    right_x = width/2 + 0.5*cm
    row_h = 0.6*cm

    c.setFont("Helvetica-Bold", 11)
    c.drawString(left_x, y - 0.9*cm, "Receipt No:")
    c.drawString(left_x, y - 1.5*cm, "Payment ID:")
    c.drawString(left_x, y - 2.1*cm, "Order ID:")

    c.drawString(right_x, y - 0.9*cm, "Date:")
    c.drawString(right_x, y - 1.5*cm, "Amount:")
    c.drawString(right_x, y - 2.1*cm, "Currency:")

    c.setFont("Helvetica", 11)
    c.drawString(left_x + 3.1*cm, y - 0.9*cm, f"PR-{pp.id:05d}")
    c.drawString(left_x + 3.1*cm, y - 1.5*cm, pp.razorpay_payment_id or "-")
    c.drawString(left_x + 3.1*cm, y - 2.1*cm, pp.razorpay_order_id or "-")

    dt = getattr(pp, 'updated_at', None) or getattr(pp, 'created_at', None)
    c.drawString(right_x + 2.2*cm, y - 0.9*cm, (dt.strftime('%d %b %Y, %I:%M %p') if dt else '-'))
    c.drawString(right_x + 2.2*cm, y - 1.5*cm, f"₹ {float(pp.amount):.2f}")
    c.drawString(right_x + 2.2*cm, y - 2.1*cm, "INR")

    y = y - 3.6*cm

    # Parties box: Billed To (Buyer) and Seller
    c.setStrokeColor(LIGHT_ORANGE)
    c.roundRect(1.5*cm, y - 4.6*cm, width - 3*cm, 4.4*cm, 8, stroke=1, fill=0)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(1.8*cm, y - 0.7*cm, "Billed To")
    c.drawString(width/2 + 0.2*cm, y - 0.7*cm, "Seller")

    buyer = pp.buyer
    seller = getattr(pp.equipment, 'seller', None)
    equip = pp.equipment

    # Left column (Buyer)
    c.setFont("Helvetica", 10)
    left_col_x = 1.8*cm
    left_w = (width/2 - 2.4*cm)
    y_left_top = y - 1.3*cm
    lines = draw_wrapped(buyer.name or buyer.email, left_col_x, y_left_top, left_w)
    y_left_top -= lines*(0.42*cm)
    if buyer.address:
        lines = draw_wrapped(buyer.address, left_col_x, y_left_top, left_w)
        y_left_top -= lines*(0.42*cm)
    if buyer.phone:
        lines = draw_wrapped(buyer.phone, left_col_x, y_left_top, left_w)
        y_left_top -= lines*(0.42*cm)

    # Right column (Seller)
    right_col_x = width/2 + 0.2*cm
    right_w = width - right_col_x - 1.8*cm
    y_right_top = y - 1.3*cm
    seller_name = getattr(seller, 'username', '') or getattr(seller, 'first_name', '') or 'Seller'
    lines = draw_wrapped(seller_name, right_col_x, y_right_top, right_w)
    y_right_top -= lines*(0.42*cm)
    if getattr(seller, 'location', None):
        lines = draw_wrapped(seller.location, right_col_x, y_right_top, right_w)
        y_right_top -= lines*(0.42*cm)

    y = y - 5.0*cm

    # Equipment details box
    c.setStrokeColor(LIGHT_ORANGE)
    c.roundRect(1.5*cm, y - 3.0*cm, width - 3*cm, 2.8*cm, 8, stroke=1, fill=0)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(1.8*cm, y - 0.7*cm, "Equipment Details")

    c.setFont("Helvetica", 10)
    label_x = 1.8*cm
    val_x = 4.5*cm
    c.drawString(label_x, y - 1.4*cm, "Name:")
    c.drawString(val_x, y - 1.4*cm, str(getattr(equip, 'name', '-') or '-'))
    c.drawString(label_x, y - 2.0*cm, "Brand:")
    c.drawString(val_x, y - 2.0*cm, str(getattr(equip, 'brand', '-') or '-'))
    c.drawString(label_x, y - 2.6*cm, "Category:")
    c.drawString(val_x, y - 2.6*cm, str(getattr(equip, 'category', '-') or '-'))

    # Footer note
    c.setFont("Helvetica-Oblique", 9)
    c.setFillColorRGB(0.35, 0.35, 0.35)
    c.drawString(1.5*cm, 1.5*cm, "Thank you for your purchase from KrishiRent.")
    c.drawRightString(width - 1.5*cm, 1.5*cm, f"Generated on {(timezone.now()).strftime('%d %b %Y, %I:%M %p')}")

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer

def my_orders(request):
    """List purchased equipments for the currently logged-in buyer (paid purchases)."""
    if not request.session.get('is_logged_in'):
        return redirect('login_request')

    buyer_email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=buyer_email).first()
    if not buyer:
        return redirect('login_request')

    orders = (
        PurchasePayment.objects
        .filter(buyer=buyer, status='paid')
        .select_related('equipment', 'equipment__seller')
        .order_by('-created_at')
    )

    return render(request, 'farmer/my_orders.html', {
        'orders': orders,
        'buyer': buyer,
    })

def _build_deposit_receipt_pdf(req):
    """Generate a PDF bytes buffer for the deposit receipt using ReportLab in a styled layout."""
    if not canvas or not A4:
        return None  # ReportLab not available

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    # Colors
    ORANGE = colors.Color(1, 0.6, 0)  # approx #FF9800
    LIGHT_ORANGE = colors.Color(1, 0.73, 0.29)

    # Helper: wrap and draw text within max width. Returns number of lines drawn.
    def draw_wrapped(text, x, y_top, max_width, font_name="Helvetica", font_size=10, leading=0.42*cm):
        text = "" if text is None else str(text)
        if not text:
            return 0
        c.setFont(font_name, font_size)
        words = text.split()
        lines = []
        line = ""
        for w in words:
            test = (line + " " + w).strip()
            if c.stringWidth(test, font_name, font_size) <= max_width:
                line = test
            else:
                if line:
                    lines.append(line)
                line = w
        if line:
            lines.append(line)
        for i, ln in enumerate(lines):
            c.drawString(x, y_top - i*leading, ln)
        return len(lines)

    # Watermark
    c.saveState()
    try:
        if hasattr(c, 'setFillAlpha'):
            c.setFillAlpha(0.07)
    except Exception:
        pass

    # Load watermark image
    watermark_image_path = 'media/logo.png'
    image = ImageReader(watermark_image_path)

    # Set larger size (adjust as needed)
    image_width = 400  # around 4 inches
    image_height = 400

    # Center the image
    x = (width - image_width) / 2
    y = (height - image_height) / 2

    # Draw the image without rotation
    c.drawImage(image, x, y, width=image_width, height=image_height, mask='auto')

    c.restoreState()

    # Left accent bar
    c.setFillColor(ORANGE)
    c.rect(1.2*cm, 1.2*cm, 0.5*cm, height - 2.4*cm, fill=1, stroke=0)

    # Header: RECEIPT + company text
    c.setFillColor(ORANGE)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(2.2*cm, height - 2.5*cm, "RECEIPT")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 10)
    c.drawRightString(width - 2*cm, height - 2.5*cm, "Krishi Rent Udupi")

    # Top info blocks: Company, Receipt #, Date
    seller = req.equipment.seller
    buyer = req.buyer
    eq = req.equipment
    deposit_amount = getattr(req, 'payment', None).amount if hasattr(req, 'payment') and req.payment else Decimal('5000.00')
    payment_id = getattr(req.payment, 'razorpay_payment_id', '') if hasattr(req, 'payment') and req.payment else ''
    order_id = getattr(req.payment, 'razorpay_order_id', '') if hasattr(req, 'payment') and req.payment else ''

    y = height - 3.7*cm
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(ORANGE)
    c.drawString(2.2*cm, y, "Company Name")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 10)
    c.drawString(2.2*cm, y - 0.5*cm, "Krishi Rent Udupi")
    c.drawString(2.2*cm, y - 1.0*cm, "krishirent80@gmail.com")
    c.drawString(2.2*cm, y - 1.5*cm, "+91 91102 73691")

    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(ORANGE)
    c.drawString(width/2 - 1.5*cm, y, "Receipt #")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 10)
    c.drawString(width/2 - 1.5*cm, y - 0.5*cm, f"{order_id or 'KR-'+str(req.id)}")

    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(ORANGE)
    c.drawString(width - 7*cm, y, "DATE")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 10)
    c.drawString(width - 7*cm, y - 0.5*cm, timezone.now().strftime("%Y-%m-%d"))

    # Bill To / Ship To (wrapped within columns)
    y -= 2.2*cm
    c.setFont("Helvetica-Bold", 10)
    c.setFillColor(ORANGE)
    c.drawString(2.2*cm, y, "BILL TO:")
    c.drawString(width/2, y, "SHIP TO:")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 10)
    # Column widths
    left_x = 2.2*cm
    right_x = width/2
    left_w = (width/2) - left_x - 0.8*cm
    right_w = (width - 2.2*cm) - right_x

    # Bill to = Buyer (wrap fields)
    y_bill_top = y - 0.5*cm
    c.setFont("Helvetica", 10)
    name_lines = draw_wrapped(buyer.name or buyer.email, left_x, y_bill_top, left_w)
    y_bill_next = y_bill_top - name_lines*(0.42*cm)
    if buyer.address:
        addr_lines = draw_wrapped(buyer.address, left_x, y_bill_next, left_w)
        y_bill_next -= addr_lines*(0.42*cm)
    mail_lines = draw_wrapped(buyer.email, left_x, y_bill_next, left_w)
    y_bill_next -= mail_lines*(0.42*cm)
    if buyer.phone:
        phone_lines = draw_wrapped(buyer.phone, left_x, y_bill_next, left_w)
        y_bill_next -= phone_lines*(0.42*cm)

    # Ship to = Seller (wrap fields)
    seller_name = getattr(seller, 'username', '') or getattr(seller, 'first_name', '') or 'Seller'
    y_ship_top = y - 0.5*cm
    s_name_lines = draw_wrapped(seller_name, right_x, y_ship_top, right_w)
    y_ship_next = y_ship_top - s_name_lines*(0.42*cm)
    if getattr(seller, 'location', None):
        s_addr_lines = draw_wrapped(seller.location, right_x, y_ship_next, right_w)
        y_ship_next -= s_addr_lines*(0.42*cm)
    s_mail_lines = draw_wrapped(seller.email, right_x, y_ship_next, right_w)
    y_ship_next -= s_mail_lines*(0.42*cm)
    if getattr(seller, 'phone', None):
        s_phone_lines = draw_wrapped(seller.phone, right_x, y_ship_next, right_w)
        y_ship_next -= s_phone_lines*(0.42*cm)

    # Items table header bar
    # Determine table top based on the lower of bill/ship sections
    y_after_blocks = min(y_bill_next, y_ship_next)
    y_table_top = y_after_blocks - 0.8*cm
    c.setFillColor(ORANGE)
    c.rect(2.2*cm, y_table_top, width - 4.4*cm, 0.8*cm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 10)
    # Columns: Description, Qty, Unit price, Amount
    col_x = [2.5*cm, width - 9*cm, width - 6*cm, width - 3.5*cm]
    c.drawString(col_x[0], y_table_top + 0.25*cm, "Description")
    c.drawRightString(col_x[1], y_table_top + 0.25*cm, "Qty")
    c.drawRightString(col_x[2], y_table_top + 0.25*cm, "Unit price")
    c.drawRightString(col_x[3], y_table_top + 0.25*cm, "Amount")

    # Table rows area
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 10)
    y_row_top = y_table_top - 0.5*cm
    # Single line item for deposit (wrap description only within its column)
    description = f"Security Deposit - {eq.name} ({getattr(eq, 'brand', '')} {getattr(eq, 'model', '')})".strip()
    desc_col_width = (col_x[1] - 8) - 2.5*cm  # slight padding before Qty
    desc_lines = draw_wrapped(description, 2.5*cm, y_row_top, desc_col_width)
    # Draw numeric columns aligned with the first line
    c.drawRightString(col_x[1], y_row_top, "1")
    c.drawRightString(col_x[2], y_row_top, f"₹{deposit_amount}")
    c.drawRightString(col_x[3], y_row_top, f"₹{deposit_amount}")

    # Single divider line just under the actual row height
    row_height = max(1, desc_lines) * (0.42*cm) + 0.25*cm
    c.setStrokeColor(colors.grey)
    y_after_row = y_row_top - row_height
    c.line(2.2*cm, y_after_row, width - 2.2*cm, y_after_row)

    # Totals block
    y_totals = y_after_row - 1.0*cm
    c.setFont("Helvetica", 10)
    c.drawRightString(width - 4.5*cm, y_totals, "Subtotal")
    c.drawRightString(width - 2.2*cm, y_totals, f"₹{deposit_amount}")
    y_totals -= 0.6*cm
    c.drawRightString(width - 4.5*cm, y_totals, "Tax")
    c.drawRightString(width - 2.2*cm, y_totals, "₹0.00")

    # Total highlight
    y_totals -= 1.0*cm
    c.setFillColor(ORANGE)
    c.rect(width - 6.5*cm, y_totals - 0.2*cm, 4.3*cm, 0.05*cm, fill=1, stroke=0)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(width - 4.5*cm, y_totals, "Total")
    c.setFillColor(ORANGE)
    c.drawRightString(width - 2.2*cm, y_totals, f"₹{deposit_amount}")

    # Extra: payment/order id small print
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 8)
    meta_y = y_totals - 0.8*cm
    if order_id:
        c.drawString(2.2*cm, meta_y, f"Order ID: {order_id}")
        meta_y -= 0.4*cm
    if payment_id:
        c.drawString(2.2*cm, meta_y, f"Payment ID: {payment_id}")

    # Footer
    c.setFont("Helvetica-Oblique", 9)
    c.setFillColor(colors.grey)
    c.drawString(2.2*cm, 1.8*cm, "Thank you")

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer

@csrf_exempt
def payment_success(request, request_id):
    # SIMPLE DEBUG: Just return what we receive
    print(f"=== PAYMENT SUCCESS CALLED ===")
    print(f"Request ID: {request_id}")
    print(f"Method: {request.method}")
    print(f"GET params: {dict(request.GET)}")
    print(f"POST params: {dict(request.POST)}")
    print("=== END DEBUG ===")
    
    # Get parameters
    if request.method == "POST":
        payment_id = request.POST.get('razorpay_payment_id')
        order_id = request.POST.get('razorpay_order_id')
        signature = request.POST.get('razorpay_signature')
    else:
        payment_id = request.GET.get('razorpay_payment_id')
        order_id = request.GET.get('razorpay_order_id')
        signature = request.GET.get('razorpay_signature')
    
    # For now, let's just update the payment without signature verification
    # to see if the basic flow works
    if payment_id and order_id:
        try:
            payment = Payment.objects.get(razorpay_order_id=order_id)
            payment.razorpay_payment_id = payment_id
            payment.status = "paid"
            payment.save()
            
            req = payment.equipment_request
            req.deposit_paid = True
            req.save()
            
            print(f"SUCCESS: Updated payment {payment.id} and equipment request {req.id}")
            # Generate and save receipt PDF
            pdf_buffer = _build_deposit_receipt_pdf(req)
            receipt_rel_path = None
            if pdf_buffer:
                receipt_dir = os.path.join(settings.MEDIA_ROOT, 'receipts')
                os.makedirs(receipt_dir, exist_ok=True)
                receipt_filename = f"deposit_receipt_{req.id}.pdf"
                receipt_path = os.path.join(receipt_dir, receipt_filename)
                with open(receipt_path, 'wb') as f:
                    f.write(pdf_buffer.read())
                receipt_rel_path = os.path.join(settings.MEDIA_URL.strip('/'), 'receipts', receipt_filename)

                # Email to buyer and seller with attachment
                try:
                    subject = 'KrishiRent Deposit Receipt'
                    duration_days = (req.to_date - req.from_date).days + 1 if (req.from_date and req.to_date) else None
                    rent_per_day = getattr(req.equipment, 'rent_price_per_day', None)
                    total_rent = (rent_per_day * duration_days) if (rent_per_day and duration_days) else None
                    body = render_to_string('farmer/payment_receipt_email.html', {
                        'req': req,
                        'buyer': req.buyer,
                        'seller': req.equipment.seller,
                        'equipment': req.equipment,
                        'duration_days': duration_days,
                        'rent_per_day': rent_per_day,
                        'total_rent': total_rent,
                    })
                    email = EmailMessage(
                        subject,
                        body,
                        settings.EMAIL_HOST_USER,
                        [req.buyer.email, req.equipment.seller.email]
                    )
                    email.content_subtype = 'html'
                    with open(receipt_path, 'rb') as f:
                        email.attach(f"DepositReceipt_{req.id}.pdf", f.read(), 'application/pdf')
                    email.send()
                except Exception as e:
                    print(f"Failed sending receipt email: {e}")

            return render(request, "farmer/payment_success.html", {"req": req, "receipt_url": receipt_rel_path})
        except Payment.DoesNotExist:
            print(f"ERROR: Payment not found for order_id: {order_id}")
            return HttpResponse(f"Payment not found for order: {order_id}")
        except Exception as e:
            print(f"ERROR: {str(e)}")
            return HttpResponse(f"Error: {str(e)}")
    else:
        print(f"ERROR: Missing parameters - payment_id: {payment_id}, order_id: {order_id}")
        return HttpResponse(f"Missing parameters - payment_id: {payment_id}, order_id: {order_id}")

def download_deposit_receipt(request, request_id):
    """Allow the buyer to download their deposit receipt PDF."""
    req = get_object_or_404(EquipmentRequest, id=request_id)
    # Auth: ensure current session is the buyer who paid
    buyer_email = request.session.get('user_email')
    if not buyer_email or req.buyer.email != buyer_email:
        return redirect('login_request')

    receipt_path = os.path.join(settings.MEDIA_ROOT, 'receipts', f'deposit_receipt_{req.id}.pdf')
    if not os.path.exists(receipt_path):
        # Try to regenerate on the fly
        pdf_buffer = _build_deposit_receipt_pdf(req)
        if not pdf_buffer:
            return HttpResponse('Receipt not available.', status=404)
        return FileResponse(pdf_buffer, as_attachment=True, filename=f'DepositReceipt_{req.id}.pdf')

    return FileResponse(open(receipt_path, 'rb'), as_attachment=True, filename=f'DepositReceipt_{req.id}.pdf')

def payment_failed(request, request_id):
    print(f"=== PAYMENT FAILED CALLED ===")
    print(f"Request ID: {request_id}")
    print(f"GET params: {dict(request.GET)}")
    print("=== END DEBUG ===")
    
    return render(request, "farmer/payment_failed.html", {"error": "Payment failed"})

def payment_failed(request, request_id):
    order_id = request.GET.get('razorpay_order_id')
    payment = Payment.objects.filter(razorpay_order_id=order_id).first()
    if payment:
        payment.status = "failed"
        payment.save()
    return render(request, "farmer/payment_failed.html")


def all_notifications_view(request):
    if not request.session.get('is_logged_in'):
        return redirect('login_request')

    email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=email).first()
    if not buyer:
        return redirect('login_request')

    # Fetch all notifications for the buyer
    notifications = BuyerNotification.objects.filter(
        buyer=buyer
    ).order_by('-created_at')

    return render(request, 'farmer/all_notifications.html', {
        'notifications': notifications
    })


def mark_notification_as_read(request, pk):
    if not request.session.get('is_logged_in'):
        return redirect('login_request')

    email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=email).first()
    if not buyer:
        return redirect('login_request')

    notification = get_object_or_404(BuyerNotification, id=pk, buyer=buyer)
    notification.is_read = True
    notification.save()

    return redirect('all_notifications')

def clear_all_notifications(request):
    """Delete all notifications for the current buyer"""
    if request.method != 'POST':
        return redirect('all_notifications')
        
    if not request.session.get('is_logged_in'):
        return redirect('login_request')
    
    email = request.session.get('user_email')
    buyer = Buyer.objects.filter(email=email).first()
    if not buyer:
        return redirect('login_request')
    
    # Delete all notifications for this buyer
    deleted_count = BuyerNotification.objects.filter(buyer=buyer).delete()
    
    # Optional: Add a success message
    # messages.success(request, f'{deleted_count[0]} notifications cleared successfully!')
    
    return redirect('all_notifications')
