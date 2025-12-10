from django.db import models
from django.utils import timezone
import os
from django.db.models import Max

def get_equipment_upload_path(instance, filename):
    equipment = instance.equipment
    folder = (
        'rent' if equipment.is_for_rent and not equipment.is_for_purchase else
        'sell' if equipment.is_for_purchase and not equipment.is_for_rent else
        'rent_and_sell'
    )
    return os.path.join('equipment', folder, filename)

def get_proof_upload_path(instance, filename):
    return os.path.join('equipment/proof_of_ownership', filename)

class Seller(models.Model):
    email = models.EmailField(unique=True)
    otp = models.CharField(max_length=6, blank=True, null=True)
    otp_created_at = models.DateTimeField(blank=True, null=True)
    username = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=15, blank=True)
    latitude = models.FloatField(blank=True, null=True)
    longitude = models.FloatField(blank=True, null=True)
    location = models.CharField(max_length=255, blank=True)
    is_blocked = models.BooleanField(default=False)

    def __str__(self):
        return self.email

class Equipment(models.Model):
    equipment_code = models.CharField(max_length=10, unique=True, blank=True)
    seller = models.ForeignKey(Seller, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    brand = models.CharField(max_length=100)
    model = models.CharField(max_length=100)
    condition = models.CharField(max_length=10, choices=[('New', 'New'), ('Used', 'Used')])
    description = models.TextField()
    is_for_rent = models.BooleanField(default=False)
    is_for_purchase = models.BooleanField(default=False)
    rent_price_per_day = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    purchase_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    purchase_date = models.DateField(null=True, blank=True)
    ownership_proof = models.FileField(upload_to=get_proof_upload_path, null=True, blank=True)
    is_approved = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    def save(self, *args, **kwargs):
        if not self.equipment_code:
            # Get max code from existing entries
            last_code = Equipment.objects.aggregate(Max('equipment_code'))['equipment_code__max']
            if last_code and last_code.startswith('EQ'):
                try:
                    last_number = int(last_code[2:])
                    next_number = last_number + 1
                except:
                    next_number = Equipment.objects.count() + 1
            else:
                next_number = 1
            self.equipment_code = f"EQ{next_number:04}"
        super().save(*args, **kwargs)

class EquipmentImage(models.Model):
    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to=get_equipment_upload_path)