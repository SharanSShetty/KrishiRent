import os
import sys

# Add current directory to path
sys.path.append(os.getcwd())

from dotenv import load_dotenv
load_dotenv()
print(f"Direct env SECRET_KEY: {os.getenv('SECRET_KEY') is not None}")

try:
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'krishi.settings')
    import django
    django.setup()
    from django.conf import settings
    print(f"Django settings SECRET_KEY: {settings.SECRET_KEY == os.getenv('SECRET_KEY')}")
    print(f"Django settings DB_PASSWORD: {settings.DATABASES['default']['PASSWORD'] == os.getenv('DB_PASSWORD')}")
except Exception as e:
    print(f"Django setup failed: {e}")
