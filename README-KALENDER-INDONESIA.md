# Kalender Indonesia — HR Belgindo

## Implementasi
- Desktop HR menambahkan menu **Kehadiran → Kalender Hari Libur Indonesia**.
- Saat menu dibuka pertama kali dan koleksi `holidays` belum berisi data 2027, Desktop HR menginisialisasi kalender resmi 2027.
- HR dapat menambah, mengubah, dan menghapus tanggal secara manual.
- Data disimpan di Firestore koleksi `holidays` dan dapat dibaca aplikasi Android HR/karyawan.
- Cuti bersama dibedakan dari hari libur nasional. Untuk perusahaan swasta, cuti bersama tidak otomatis berarti perusahaan tutup; ikuti keputusan perusahaan.

## Format dokumen Firestore
Document ID: `YYYY-MM-DD_national` atau `YYYY-MM-DD_joint_leave`.

Fields: `date` (YYYY-MM-DD), `name`, `type` (`national` / `joint_leave`), `year`, `source`, `updatedAt`.

## Firestore Rules
Gabungkan isi `FIRESTORE-HOLIDAYS-RULES.txt` ke dalam rules yang sudah digunakan. Jangan mengganti seluruh rules. Desktop HR menggunakan Firebase Admin SDK untuk menulis; aplikasi Android hanya perlu membaca.

## Data resmi 2027
Diimpor berdasarkan SKB 3 Menteri Nomor 1205 Tahun 2026, Nomor 3 Tahun 2026, dan Nomor 2 Tahun 2026. Ada 18 tanggal hari libur nasional dan 8 tanggal cuti bersama.
Sumber resmi: https://setneg.go.id/baca/index/inilah_skb_3_menteri_libur_nasional_dan_cuti_bersama_2027

## Batas pengujian
Uji sintaks Python dan 13 tes Desktop yang tersedia lulus. Koneksi Firestore nyata belum diuji dari lingkungan ini. APK HR belum dibangun karena Gradle wrapper/runtime build tidak tersedia.

## Sinkronisasi lembur Mandor v1.4.3

Tab **Lembur** menampilkan pengajuan yang masih menunggu keputusan Mandor, keputusan persetujuan/penolakan, target jam selesai, serta waktu pelaksanaan aktual. HR Desktop hanya memantau; keputusan pengajuan tetap dilakukan oleh Mandor/Koordinator melalui aplikasi Mandor/HR Portal Android. Pastikan Cloud Functions dan Firestore Rules versi sinkronisasi lembur sudah diterapkan dari source employee/backend yang sesuai sebelum menguji alur lintas aplikasi.
