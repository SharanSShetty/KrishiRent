from django.shortcuts import render, redirect,get_object_or_404
from django.contrib import messages
from .models import Admin
from holder.models import Equipment, EquipmentImage,Seller
from django.conf import settings
import os
from django.core.mail import send_mail
from django.template.loader import render_to_string
from farmer.models import EquipmentRequest, PurchasePayment
from farmer.models import ComplaintReview
from django.core.mail import EmailMessage
import json
from datetime import datetime, timedelta
from django.shortcuts import render, redirect
from django.db import connection
import random
from django.contrib.auth.hashers import make_password
from django.utils import timezone
from django.contrib.auth.hashers import check_password
from django.utils.html import strip_tags

def login_view(request):
    if request.method == 'POST':
        email = request.POST['email']
        password = request.POST['password']

        try:
            admin = Admin.objects.get(email=email)
            if check_password(password, admin.password):
                request.session['admin_id'] = admin.id
                request.session['admin_email'] = admin.email
                return redirect('dashboard_view')
            else:
                messages.error(request, 'Invalid email or password.')
        except Admin.DoesNotExist:
            messages.error(request, 'Invalid email or password.')
        return redirect('login')

    return render(request, 'Admin/login.html')

def dashboard_view(request):
    if 'admin_id' not in request.session:
        return redirect('login')
    
    # Get counts from the database
    with connection.cursor() as cursor:
        # Count sellers from holder_seller table
        cursor.execute("SELECT COUNT(*) FROM holder_seller")
        total_sellers = cursor.fetchone()[0]
        
        # Count buyers from farmer_buyer table
        cursor.execute("SELECT COUNT(*) FROM farmer_buyer")
        total_buyers = cursor.fetchone()[0]
        
        # Count total equipment from holder_equipment table
        cursor.execute("SELECT COUNT(*) FROM holder_equipment")
        total_equipments = cursor.fetchone()[0]
        
        # Get monthly equipment data starting from June 2025
        cursor.execute("""
            SELECT 
                DATE_FORMAT(created_at, '%Y-%m') as month,
                'rent' as type,
                COUNT(*) as count
            FROM holder_equipment 
            WHERE created_at >= '2025-06-01'
            AND is_for_rent = 1
            GROUP BY DATE_FORMAT(created_at, '%Y-%m')
            
            UNION ALL
            
            SELECT 
                DATE_FORMAT(created_at, '%Y-%m') as month,
                'sell' as type,
                COUNT(*) as count
            FROM holder_equipment 
            WHERE created_at >= '2025-06-01'
            AND is_for_purchase = 1
            GROUP BY DATE_FORMAT(created_at, '%Y-%m')
            
            ORDER BY month ASC, type ASC
        """)
        
        monthly_raw_data = cursor.fetchall()
    
    # Process monthly data for the chart
    monthly_equipment_data = process_monthly_data(monthly_raw_data)
    
    context = {
        'email': request.session['admin_email'],
        'total_sellers': total_sellers,
        'total_buyers': total_buyers,
        'total_equipments': total_equipments,
        'monthly_equipment_data': json.dumps(monthly_equipment_data),
    }
    
    return render(request, 'Admin/dashboard.html', context)

def process_monthly_data(raw_data):
    """Process raw monthly data into chart-ready format starting from June 2025"""
    
    # Generate months from June 2025 to current month
    start_date = datetime(2025, 6, 1)
    current_date = datetime.now()
    
    months = []
    current = start_date
    while current <= current_date:
        months.append(current.strftime('%Y-%m'))
        # Move to next month
        if current.month == 12:
            current = current.replace(year=current.year + 1, month=1)
        else:
            current = current.replace(month=current.month + 1)
    
    # Initialize data arrays
    rent_data = [0] * len(months)
    sell_data = [0] * len(months)
    
    # Create month labels for display
    month_labels = []
    for month in months:
        month_obj = datetime.strptime(month, '%Y-%m')
        month_labels.append(month_obj.strftime('%b %Y'))
    
    # Process raw data
    for row in raw_data:
        month, listing_type, count = row
        if month in months:
            month_index = months.index(month)
            if listing_type == 'rent':
                rent_data[month_index] = count
            elif listing_type == 'sell':
                sell_data[month_index] = count
    
    return {
        'labels': month_labels,
        'rent_data': rent_data,
        'sell_data': sell_data
    }

def logout_view(request):
    request.session.flush() 
    return redirect('login')

def admin_approval(request):
    if 'admin_id' not in request.session:
        return redirect('login')  # adjust if needed

    pending_equipment = Equipment.objects.filter(is_approved=False)
    return render(request, 'Admin/approve.html', {
        'equipments': pending_equipment
    })

def approve_equipment(request, equipment_id):
    if 'admin_id' not in request.session:
        return redirect('login')

    try:
        equipment = Equipment.objects.get(id=equipment_id)
        equipment.is_approved = True
        equipment.save()

        # Send email to seller about approval
        subject = 'Your Equipment Has Been Approved'
        seller_email = equipment.seller.email
        context = {
            'seller': equipment.seller,
            'equipment': equipment,
        }
        message = render_to_string('Admin/accept.html', context)
        send_mail(
            subject,
            '',
            settings.DEFAULT_FROM_EMAIL,
            [seller_email],
            html_message=message
        )

    except Equipment.DoesNotExist:
        pass

    return redirect('admin_approval')

def reject_equipment(request, equipment_id):
    if 'admin_id' not in request.session:
        return redirect('login')

    try:
        equipment = Equipment.objects.get(id=equipment_id)
        seller_email = equipment.seller.email  # Save email before deleting

        # Delete all associated images
        for img in equipment.images.all():
            img_path = os.path.join(settings.MEDIA_ROOT, img.image.name)
            if os.path.exists(img_path):
                os.remove(img_path)
        equipment.images.all().delete()

        # Delete ownership proof
        if equipment.ownership_proof:
            proof_path = os.path.join(settings.MEDIA_ROOT, equipment.ownership_proof.name)
            if os.path.exists(proof_path):
                os.remove(proof_path)

        # Prepare email content before deletion
        subject = 'Your Equipment Submission Has Been Rejected'
        context = {
            'seller': equipment.seller,
            'equipment_name': equipment.name,
        }
        message = render_to_string('Admin/reject.html', context)
        send_mail(
            subject,
            '',
            settings.DEFAULT_FROM_EMAIL,
            [seller_email],
            html_message=message
        )

        equipment.delete()

    except Equipment.DoesNotExist:
        pass

    return redirect('admin_approval')

def admin_manage_equipment(request):
    if 'admin_id' not in request.session:
        return redirect('login')

    if request.method == 'POST':
        equipment_id = request.POST.get('equipment_id')
        equipment = get_object_or_404(Equipment, id=equipment_id, is_approved=True)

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

        for img in request.FILES.getlist('images'):
            EquipmentImage.objects.create(equipment=equipment, image=img)

        return redirect('admin_manage_equipment')

    equipments = Equipment.objects.select_related('seller').filter(is_approved=True).order_by('-created_at')

    # Derive status flags for overlays
    eq_ids = list(equipments.values_list('id', flat=True))
    rented_ids = set(
        EquipmentRequest.objects.filter(
            equipment_id__in=eq_ids,
            status='approved',
            is_returned=False,
        ).values_list('equipment_id', flat=True)
    )
    # Consider an equipment as SOLD if there's a successful purchase payment
    sold_ids = set(
        PurchasePayment.objects.filter(
            equipment_id__in=eq_ids,
            status='paid',
        ).values_list('equipment_id', flat=True)
    )

    # Attach flags to each equipment for template conditions
    for eq in equipments:
        # A sold equipment should not be considered currently rented overlay-wise
        setattr(eq, 'is_sold', eq.id in sold_ids)
        setattr(eq, 'is_currently_rented', (eq.id in rented_ids) and (eq.id not in sold_ids))

    return render(request, 'Admin/manage.html', {'equipments': equipments})

def admin_delete_equipment(request, equipment_id):
    if 'admin_id' not in request.session:
        return redirect('login')

    equipment = get_object_or_404(Equipment, id=equipment_id)

    # Delete equipment images
    for img in equipment.images.all():
        if img.image and os.path.exists(img.image.path):
            os.remove(img.image.path)
        img.delete()

    # Delete ownership proof
    if equipment.ownership_proof and os.path.exists(equipment.ownership_proof.path):
        os.remove(equipment.ownership_proof.path)

    equipment.delete()

    return redirect('admin_manage_equipment')

def seller_list(request):
    if 'admin_id' not in request.session:
        return redirect('login')
    
    sellers = Seller.objects.all()
    return render(request, 'Admin/seller_list.html', {'sellers': sellers})

from django.contrib.sessions.models import Session
def toggle_block(request, seller_id):
    if 'admin_id' not in request.session:
        return redirect('login')
    
    seller = get_object_or_404(Seller, id=seller_id)
    seller.is_blocked = not seller.is_blocked
    seller.save()
    # If seller has just been blocked, invalidate all their active sessions
    if seller.is_blocked:
        try:
            # Iterate over all sessions and delete those belonging to this seller
            for session in Session.objects.all():
                data = session.get_decoded()
                # Seller sessions store either 'seller_id' or 'email'
                if data.get('seller_id') == seller.id or data.get('email') == seller.email:
                    session.delete()
        except Exception as e:
            # Fail-safe: don't block redirect if session cleanup fails
            print(f"Session cleanup error for seller {seller.id}: {e}")
    return redirect('seller_list')

def admin_feedback_view(request):
    # Use manager app's session check
    if 'admin_id' not in request.session:
        return redirect('login')
    reviews = ComplaintReview.objects.select_related('buyer', 'equipment', 'equipment__seller').order_by('-created_at')
    return render(request, 'Admin/complaints_reviews.html', {
        'reviews': reviews,
        'email': request.session.get('admin_email'),
    })

from django.db import connection, transaction

def admin_feedback_clear(request):
    if 'admin_id' not in request.session:
        return redirect('login')
    if request.method == 'POST':
        try:
            with transaction.atomic():
                complaint_ids = list(ComplaintReview.objects.values_list('id', flat=True))
                if complaint_ids:
                    in_comp_ph = ','.join(['%s'] * len(complaint_ids))
                    with connection.cursor() as cursor:
                        # 1) Collect thread IDs for these complaints
                        cursor.execute(
                            f"SELECT id FROM farmer_complaintthread WHERE complaint_id IN ({in_comp_ph})",
                            complaint_ids,
                        )
                        thread_ids = [row[0] for row in cursor.fetchall()]
                        # 2) Delete messages in those threads
                        if thread_ids:
                            in_thread_ph = ','.join(['%s'] * len(thread_ids))
                            cursor.execute(
                                f"DELETE FROM farmer_complaintmessage WHERE thread_id IN ({in_thread_ph})",
                                thread_ids,
                            )
                        # 3) Delete threads for these complaints
                        cursor.execute(
                            f"DELETE FROM farmer_complaintthread WHERE complaint_id IN ({in_comp_ph})",
                            complaint_ids,
                        )
                    # 4) Delete complaints/reviews
                    ComplaintReview.objects.filter(id__in=complaint_ids).delete()
            messages.success(request, 'All complaints and reviews have been cleared.')
        except Exception as e:
            messages.error(request, f'Failed to clear feedback: {e}')
    return redirect('admin_feedback_view')

def send_otp(email, request):
    otp = str(random.randint(100000, 999999))
    request.session['reset_otp'] = otp
    request.session['reset_otp_time'] = timezone.now().timestamp()
    
    # Render HTML email template
    html_message = render_to_string('Admin/otp.html', {
        'otp': otp,
        'email': email,
        'expiry_minutes': 5
    })
    
    # Create plain text version (fallback)
    plain_message = strip_tags(html_message)
    
    try:
        send_mail(
            subject='Your OTP for Password Reset',
            message=plain_message,
            html_message=html_message,  # HTML version
            from_email='your_email@example.com',  # Replace with your email
            recipient_list=[email],
            fail_silently=False,
        )
        return True
    except Exception as e:
        print(f"Email sending failed: {e}")
        return False

def forgot_reset_view(request):
    step = 'email'
    context = {}

    if request.method == 'POST':
        action = request.POST.get('action')

        # Step 1: Send OTP
        if action == 'send_email':
            email = request.POST.get('email')
            try:
                admin = Admin.objects.get(email=email)
                # Clear any existing session data when starting fresh
                request.session.pop('otp_verified', None)
                request.session.pop('reset_otp', None)
                request.session.pop('reset_otp_time', None)
                
                request.session['reset_email'] = email
                send_otp(email, request)
                step = 'otp'
            except Admin.DoesNotExist:
                messages.error(request, "Email is not registered.")
                step = 'email'

        # Step 2: Verify OTP
        elif action == 'verify_otp':
            user_otp = request.POST.get('otp')
            otp_sent = request.session.get('reset_otp')
            otp_time = request.session.get('reset_otp_time')

            if otp_sent and otp_time:
                if timezone.now().timestamp() - otp_time > 300:  # 5 minutes
                    messages.error(request, "OTP expired. Please resend.")
                    # Clear expired OTP data
                    request.session.pop('reset_otp', None)
                    request.session.pop('reset_otp_time', None)
                    step = 'otp'
                elif user_otp == otp_sent:
                    request.session['otp_verified'] = True
                    step = 'reset'
                else:
                    messages.error(request, "Invalid OTP.")
                    step = 'otp'
            else:
                messages.error(request, "OTP session expired. Try again.")
                # Clear session and start over
                request.session.flush()
                step = 'email'

        # Step 3: Resend OTP
        elif action == 'resend_otp':
            email = request.session.get('reset_email')
            if email:
                # Clear old OTP before sending new one
                request.session.pop('reset_otp', None)
                request.session.pop('reset_otp_time', None)
                send_otp(email, request)
                messages.success(request, "OTP resent successfully.")
                step = 'otp'
            else:
                messages.error(request, "Session expired. Enter email again.")
                request.session.flush()
                step = 'email'

        # Step 4: Reset Password
        elif action == 'reset_password':
            # Check if OTP was verified and is still valid
            if not request.session.get('otp_verified'):
                messages.error(request, "Session expired. Please start again.")
                request.session.flush()
                return redirect('forgot_reset_view')  # Redirect to start fresh
                
            password = request.POST.get('password')
            confirm_password = request.POST.get('confirm_password')
            if password != confirm_password:
                messages.error(request, "Passwords do not match.")
                step = 'reset'
            else:
                email = request.session.get('reset_email')
                try:
                    admin = Admin.objects.get(email=email)
                    admin.password = make_password(password)
                    admin.save()
                    # Clear all session data after successful reset
                    request.session.flush()
                    messages.success(request, "Password reset successfully.")
                    return redirect('login')  # Replace with your login page
                except Admin.DoesNotExist:
                    messages.error(request, "User not found.")
                    request.session.flush()
                    step = 'email'

    else:
        # GET request - always start from beginning (clear any existing session)
        request.session.flush()
        step = 'email'

    context['step'] = step
    return render(request, 'Admin/forgot_password.html', context)