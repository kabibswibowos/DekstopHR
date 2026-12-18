"""Embedded public client configuration for the Hadiranku HR desktop app.

Only public client settings belong here. Never put Firebase service-account JSON,
OAuth client secrets, Supabase service_role keys, or other administrator credentials
in a desktop binary.
"""

# Firebase web/client settings supplied by the owner. These are public client
# identifiers and do not grant access without valid Auth/Firestore security rules.
FIREBASE_API_KEY = "AIzaSyBuKy-yHc_Dnxoel0-xHC9CsdBhPDzi4Lg"
FIREBASE_AUTH_DOMAIN = "absensi-cc4d3.firebaseapp.com"
FIREBASE_PROJECT_ID = "absensi-cc4d3"
FIREBASE_STORAGE_BUCKET = "absensi-cc4d3.firebasestorage.app"
FIREBASE_MESSAGING_SENDER_ID = "892028468317"
FIREBASE_APP_ID = "1:892028468317:web:890e0779a5e20bb78461b4"
FIREBASE_MEASUREMENT_ID = "G-PXNV0Z227Y"
# Client ID supplied by the owner. Verify in Google Cloud that its application
# type is Desktop app; the OAuth sign-in flow is not implemented yet.
GOOGLE_OAUTH_CLIENT_ID = "892028468317-kukks7vfj982npu2bvu1oerhtgshsqe0.apps.googleusercontent.com"

# Supabase publishable client settings supplied by the owner.
# Publishable keys are public identifiers; access still depends on correct RLS/storage policies.
SUPABASE_URL = "https://hxklalphvqoogynlsgks.supabase.co"
SUPABASE_PUBLISHABLE_KEY = "sb_publishable_6TDXmPzXYCdrdoLAqBvStA_n6iVpXjA"
SUPABASE_BUCKET = "absensi"
SUPABASE_REGION = "ap-south-1"
SUPABASE_STORAGE_S3_ENDPOINT = "https://hxklalphvqoogynlsgks.storage.supabase.co/storage/v1/s3"

# Initial attendance configuration, not a sample employee record.
WORK_SITE_LATITUDE = -7.050674
WORK_SITE_LONGITUDE = 110.632633
WORK_SITE_RADIUS_METERS = 100
TIMEZONE = "Asia/Jakarta"
WORK_START = "08:00"
WORK_END = "16:00"
HR_CONTACT_EMAIL = "kabib.belgindo@gmail.com"
REMINDER_0800_DEFAULT = True
REMINDER_1600_DEFAULT = True
PHOTO_PURGE_DAY = 10
