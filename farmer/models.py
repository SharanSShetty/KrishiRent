from django.db import models
from holder.models import Equipment
from django.utils import timezone
from django.core.validators import RegexValidator
import os

def aadhaar_image_upload_path(instance, filename):
    """Generate upload path for Aadhaar images"""
    # Get file extension
    ext = filename.split('.')[-1].lower()
    # Create filename using email and timestamp
    import time
    timestamp = str(int(time.time()))
    filename = f"{instance.email.split('@')[0]}_{timestamp}.{ext}"
    return os.path.join('Aadhaar', filename)

class Buyer(models.Model):
    email = models.EmailField(unique=True)
    otp = models.CharField(max_length=10, blank=True, null=True)
    otp_created_at = models.DateTimeField(auto_now_add=True)
    
    name = models.CharField(max_length=100, blank=True, null=True)
    profile_image = models.URLField(blank=True, null=True)
    phone = models.CharField(max_length=15, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    
    # New Aadhaar fields
    aadhaar_validator = RegexValidator(
        regex=r'^\d{12}$',
        message="Aadhaar number must be exactly 12 digits"
    )
    aadhaar_number = models.CharField(
        max_length=12, 
        validators=[aadhaar_validator],
        blank=True, 
        null=True,
        help_text="12-digit Aadhaar card number"
    )
    aadhaar_image = models.ImageField(
        upload_to=aadhaar_image_upload_path,
        blank=True,
        null=True,
        help_text="Upload Aadhaar card image (JPG, PNG, PDF supported)"
    )
    aadhaar_uploaded_at = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        # Update aadhaar_uploaded_at when image is uploaded
        if self.aadhaar_image and not self.aadhaar_uploaded_at:
            from django.utils import timezone
            self.aadhaar_uploaded_at = timezone.now()
        super().save(*args, **kwargs)

    

class EquipmentRequest(models.Model):
    REQUEST_TYPE_CHOICES = (
        ('rent', 'Rent'),
    )

    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('returned', 'Returned'),
    )

    buyer = models.ForeignKey(Buyer, on_delete=models.CASCADE)
    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE)
    request_type = models.CharField(max_length=10, choices=REQUEST_TYPE_CHOICES, default='rent')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    from_date = models.DateField()
    to_date = models.DateField()
    deposit_paid = models.BooleanField(default=False)  # Only for rental
    timestamp = models.DateTimeField(default=timezone.now)
    # Return tracking
    is_returned = models.BooleanField(default=False)
    returned_at = models.DateField(blank=True, null=True)
    fine_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    refund_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.buyer.name} - {self.equipment.name} (Rent) - {self.status}"
    
class PurchaseRequest(models.Model):
    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    )

    buyer = models.ForeignKey(Buyer, on_delete=models.CASCADE)
    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    timestamp = models.DateTimeField(default=timezone.now)  # No deposit field

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.buyer.name} - {self.equipment.name} (Buy) - {self.status}"
    

class BuyerNotification(models.Model):
    buyer = models.ForeignKey('Buyer', on_delete=models.CASCADE)
    equipment_request = models.ForeignKey('EquipmentRequest', on_delete=models.CASCADE)  # Only rental requests
    message = models.TextField()
    link = models.URLField(blank=True, null=True)
    is_read = models.BooleanField(default=False)
    is_popup_shown = models.BooleanField(default=False)  # Add this field to prevent duplicate popups
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Notification for {self.buyer.name} - {self.equipment_request.equipment.name}"
    
class Payment(models.Model):
    equipment_request = models.OneToOneField(EquipmentRequest, on_delete=models.CASCADE)
    razorpay_order_id = models.CharField(max_length=255, unique=True)
    razorpay_payment_id = models.CharField(max_length=255, blank=True, null=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=50, default="created")  # created, paid, failed
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"Payment for Request #{self.equipment_request.id} - {self.status}"

class PurchasePayment(models.Model):
    buyer = models.ForeignKey(Buyer, on_delete=models.CASCADE)
    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE)
    razorpay_order_id = models.CharField(max_length=255, unique=True)
    razorpay_payment_id = models.CharField(max_length=255, blank=True, null=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=50, default="created")  # created, paid, failed
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"PurchasePayment for {self.equipment.name} by {self.buyer.email} - {self.status}"

class ComplaintReview(models.Model):
    TYPE_CHOICES = (
        ('complaint', 'Complaint'),
        ('review', 'Review'),
    )

    ORIGIN_CHOICES = (
        ('rent', 'Rent'),
        ('purchase', 'Purchase'),
    )

    buyer = models.ForeignKey(Buyer, on_delete=models.CASCADE)
    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE)
    kind = models.CharField(max_length=10, choices=TYPE_CHOICES)
    origin = models.CharField(max_length=10, choices=ORIGIN_CHOICES)
    rating = models.PositiveSmallIntegerField(blank=True, null=True)
    message = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_kind_display()} by {self.buyer.email} on {self.equipment.name}"