from django.contrib import admin
from .models import ComplaintReview

# Register your models here.

@admin.register(ComplaintReview)
class ComplaintReviewAdmin(admin.ModelAdmin):
    list_display = ('id', 'kind', 'origin', 'equipment', 'buyer', 'rating', 'created_at')
    list_filter = ('kind', 'origin', 'created_at')
    search_fields = ('equipment__name', 'equipment__brand', 'buyer__email', 'message')
