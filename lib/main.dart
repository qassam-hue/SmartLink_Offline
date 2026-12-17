import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:nearby_connections/nearby_connections.dart';
import 'package:path_provider/path_provider.dart';
import 'package:permission_handler/permission_handler.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const SmartLinkApp());
}

class SmartLinkApp extends StatelessWidget {
  const SmartLinkApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'SmartLink Offline',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF08111E),
        colorScheme: const ColorScheme.dark(
          primary: Color(0xFF0EA5E9),
          secondary: Color(0xFF22C55E),
          surface: Color(0xFF101D31),
        ),
        useMaterial3: true,
      ),
      builder: (context, child) {
        return Directionality(
          textDirection: TextDirection.rtl,
          child: child ?? const SizedBox.shrink(),
        );
      },
      home: const HomeScreen(),
    );
  }
}

class ReceivedItem {
  final String name;
  final String path;
  final int size;
  final bool isImage;

  ReceivedItem({
    required this.name,
    required this.path,
    required this.size,
    required this.isImage,
  });
}

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen>
    with SingleTickerProviderStateMixin {
  static const String _serviceId = 'com.smartlink.offline';
  static const Strategy _strategy = Strategy.P2P_POINT_TO_POINT;

  late final TabController _tabController;
  final TextEditingController _codeController = TextEditingController();

  // Connection state
  bool _isAdvertising = false;
  bool _isDiscovering = false;
  String? _roomCode;
  String? _connectedEndpointId;
  String? _connectedPeerName;
  String _status =
      'جاهز للنقل بدون إنترنت. فعّل البلوتوث والواي فاي والموقع (GPS) على الجهازين.';

  // Transfer progress
  double _progress = 0.0;
  bool _isTransferring = false;
  String _transferLabel = '';

  // Pending metadata / file URIs matched by Nearby payloadId
  final Map<int, String> _payloadFileNames = {};
  final Map<int, int> _payloadFileSizes = {};
  final Map<int, String> _pendingFileUris = {};

  final List<String> _sentFiles = [];
  final List<ReceivedItem> _receivedFiles = [];

  @override
  void initState() {
    super.initState();
    _tabController = TabController(length: 2, vsync: this);
  }

  @override
  void dispose() {
    _stopAll();
    _tabController.dispose();
    _codeController.dispose();
    super.dispose();
  }

  Future<bool> _ensurePermissions() async {
    final permissions = <Permission>[
      Permission.location,
      Permission.bluetoothAdvertise,
      Permission.bluetoothConnect,
      Permission.bluetoothScan,
      Permission.nearbyWifiDevices,
      Permission.photos,
      Permission.storage,
    ];

    final results = await permissions.request();
    final locationOk = results[Permission.location]?.isGranted ?? false;
    final nearbyOk = (results[Permission.nearbyWifiDevices]?.isGranted ?? true);

    if (!locationOk && !nearbyOk) {
      _setStatus('يرجى منح صلاحيات الموقع والأجهزة القريبة ليتمكن التطبيق من الربط أوفلاين.');
      return false;
    }
    return true;
  }

  void _setStatus(String msg) {
    if (!mounted) return;
    setState(() => _status = msg);
  }

  String _generateCode6() {
    final rnd = Random.secure();
    return (100000 + rnd.nextInt(900000)).toString();
  }

  String _formatBytes(int bytes) {
    if (bytes < 1024) return '$bytes B';
    if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
    return '${(bytes / (1024 * 1024)).toStringAsFixed(2)} MB';
  }

  bool _isImageName(String name) {
    final lower = name.toLowerCase();
    return lower.endsWith('.jpg') ||
        lower.endsWith('.jpeg') ||
        lower.endsWith('.png') ||
        lower.endsWith('.webp') ||
        lower.endsWith('.gif');
  }

  Future<void> _stopAll() async {
    try {
      await Nearby().stopAdvertising();
      await Nearby().stopDiscovery();
      await Nearby().stopAllEndpoints();
    } catch (_) {}
    if (!mounted) return;
    setState(() {
      _isAdvertising = false;
      _isDiscovering = false;
      _connectedEndpointId = null;
      _connectedPeerName = null;
      _isTransferring = false;
      _progress = 0.0;
      _roomCode = null;
      _status = 'تم إغلاق نقطة الاتصال.';
    });
  }

  // ---------------- SENDER FLOW ----------------
  Future<void> _startSenderPoint() async {
    if (!await _ensurePermissions()) return;
    await _stopAll();

    final code = _generateCode6();
    setState(() {
      _roomCode = code;
      _isAdvertising = true;
      _status = 'جاري فتح نقطة الاتصال بالرمز $code ...';
    });

    try {
      final started = await Nearby().startAdvertising(
        'SL-$code',
        _strategy,
        serviceId: _serviceId,
        onConnectionInitiated: (String id, ConnectionInfo info) async {
          _setStatus('جهاز مستقبِل يطلب الربط (${info.endpointName})... جاري القبول تلقائياً.');
          await _acceptEndpoint(id);
        },
        onConnectionResult: (String id, Status status) {
          if (status == Status.CONNECTED) {
            Nearby().stopAdvertising();
            if (!mounted) return;
            setState(() {
              _isAdvertising = false;
              _connectedEndpointId = id;
              _connectedPeerName = 'جهاز مستقبِل متصل';
              _status = 'تم الربط بنجاح بدون إنترنت! اختر الصور أو الملفات وأرسلها الآن.';
            });
          } else {
            _setStatus('تعذر إكمال الربط مع المستقبِل. حاول مجدداً.');
          }
        },
        onDisconnected: (String id) {
          if (!mounted) return;
          setState(() {
            _connectedEndpointId = null;
            _connectedPeerName = null;
            _isTransferring = false;
            _status = 'انقطع الاتصال مع الجهاز المستقبِل.';
          });
        },
      );

      if (!started) {
        setState(() {
          _isAdvertising = false;
          _status = 'تعذر بدء البث المحلي. تأكد من تشغيل Wi-Fi والبلوتوث وGPS.';
        });
      } else {
        _setStatus('النقطة جاهزة! أعطِ الرمز $code للجوال الثاني ليتصل بك فوراً.');
      }
    } catch (e) {
      setState(() {
        _isAdvertising = false;
        _status = 'خطأ أثناء فتح النقطة: $e';
      });
    }
  }

  // ---------------- RECEIVER FLOW ----------------
  Future<void> _startReceiverSearch() async {
    final code = _codeController.text.trim();
    if (!RegExp(r'^\d{6}$').hasMatch(code)) {
      _setStatus('أدخل رمزاً صحيحاً مكوّناً من 6 أرقام.');
      return;
    }
    if (!await _ensurePermissions()) return;
    await _stopAll();

    setState(() {
      _roomCode = code;
      _isDiscovering = true;
      _status = 'جاري البحث عن نقطة المرسِل بالرمز $code بدون إنترنت...';
    });

    try {
      final started = await Nearby().startDiscovery(
        'Receiver',
        _strategy,
        serviceId: _serviceId,
        onEndpointFound: (String id, String name, String serviceId) async {
          if (name == 'SL-$code') {
            await Nearby().stopDiscovery();
            if (!mounted) return;
            setState(() {
              _isDiscovering = false;
              _status = 'تم العثور على المرسِل! جاري إنشاء الاتصال المباشر...';
            });
            await Nearby().requestConnection(
              'جوال مستقبِل',
              id,
              onConnectionInitiated: (String eid, ConnectionInfo info) async {
                await _acceptEndpoint(eid);
              },
              onConnectionResult: (String eid, Status status) {
                if (status == Status.CONNECTED) {
                  if (!mounted) return;
                  setState(() {
                    _connectedEndpointId = eid;
                    _connectedPeerName = 'مرسِل ($code)';
                    _status = 'تم الربط بالمرسِل بنجاح! بانتظار استلام الصور والملفات...';
                  });
                } else {
                  _setStatus('فشل الاتصال بالمرسِل. أعد المحاولة.');
                }
              },
              onDisconnected: (String eid) {
                if (!mounted) return;
                setState(() {
                  _connectedEndpointId = null;
                  _connectedPeerName = null;
                  _isTransferring = false;
                  _status = 'انقطع الاتصال مع المرسِل.';
                });
              },
            );
          }
        },
        onEndpointLost: (String? id) {},
      );

      if (!started) {
        setState(() {
          _isDiscovering = false;
          _status = 'تعذر بدء البحث. تأكد من تشغيل Wi-Fi والبلوتوث وGPS.';
        });
      }
    } catch (e) {
      setState(() {
        _isDiscovering = false;
        _status = 'خطأ أثناء البحث: $e';
      });
    }
  }

  // ---------------- SHARED ACCEPT & PAYLOAD HANDLING ----------------
  Future<void> _acceptEndpoint(String endpointId) async {
    await Nearby().acceptConnection(
      endpointId,
      onPayLoadRecieved: (String eid, Payload payload) {
        if (payload.type == PayloadType.BYTES && payload.bytes != null) {
          try {
            final text = utf8.decode(payload.bytes!);
            final map = jsonDecode(text) as Map<String, dynamic>;
            if (map['type'] == 'meta') {
              final pid = map['payloadId'] as int;
              _payloadFileNames[pid] = map['name'] as String;
              _payloadFileSizes[pid] = (map['size'] as num).toInt();
            }
          } catch (_) {}
        } else if (payload.type == PayloadType.FILE && payload.uri != null) {
          _pendingFileUris[payload.id] = payload.uri!;
          if (mounted) {
            setState(() {
              _isTransferring = true;
              _progress = 0.0;
              _transferLabel =
                  'جاري استلام: ${_payloadFileNames[payload.id] ?? 'ملف وارد'}';
            });
          }
        }
      },
      onPayloadTransferUpdate: (String eid, PayloadTransferUpdate update) async {
        if (update.totalBytes > 0) {
          final ratio = update.bytesTransferred / update.totalBytes;
          if (mounted) {
            setState(() {
              _isTransferring = update.status == PayloadStatus.IN_PROGRESS;
              _progress = ratio.clamp(0.0, 1.0);
            });
          }
        }

        if (update.status == PayloadStatus.SUCCESS &&
            _pendingFileUris.containsKey(update.id)) {
          final uri = _pendingFileUris.remove(update.id)!;
          final rawName =
              _payloadFileNames.remove(update.id) ?? 'file_${update.id}.bin';
          final size = _payloadFileSizes.remove(update.id) ?? update.totalBytes;
          await _saveIncomingFile(uri, rawName, size);
        } else if (update.status == PayloadStatus.FAILURE) {
          _pendingFileUris.remove(update.id);
          _setStatus('فشل نقل أحد الملفات. تأكد من قرب الجهازين.');
        }
      },
    );
  }

  Future<void> _saveIncomingFile(String uri, String fileName, int size) async {
    try {
      final baseDir =
          await getExternalStorageDirectory() ?? await getApplicationDocumentsDirectory();
      final outDir = Directory('${baseDir.path}/SmartLink_Received');
      if (!await outDir.exists()) {
        await outDir.create(recursive: true);
      }
      final safeName = fileName.replaceAll(RegExp(r'[\\/:*?"<>|]'), '_');
      final destPath = '${outDir.path}/${DateTime.now().millisecondsSinceEpoch}_$safeName';
      await Nearby().copyFileAndDeleteOriginal(uri, destPath);

      if (!mounted) return;
      setState(() {
        _isTransferring = false;
        _progress = 1.0;
        _receivedFiles.insert(
          0,
          ReceivedItem(
            name: safeName,
            path: destPath,
            size: size,
            isImage: _isImageName(safeName),
          ),
        );
        _status = 'تم استلام وحفظ: $safeName (${_formatBytes(size)})';
      });
    } catch (e) {
      _setStatus('تم استلام الملف لكن تعذر نقله للمجلد: $e');
    }
  }

  Future<void> _pickAndSendFiles() async {
    if (_connectedEndpointId == null) {
      _setStatus('لم يتصل الجهاز المستقبِل بعد.');
      return;
    }

    final result = await FilePicker.platform.pickFiles(allowMultiple: true);
    if (result == null || result.files.isEmpty) return;

    for (final f in result.files) {
      final path = f.path;
      if (path == null) continue;
      final file = File(path);
      final size = await file.length();

      setState(() {
        _isTransferring = true;
        _progress = 0.0;
        _transferLabel = 'جاري إرسال: ${f.name}';
      });

      final payloadId =
          await Nearby().sendFilePayload(_connectedEndpointId!, path);
      final metaBytes = Uint8List.fromList(
        utf8.encode(
          jsonEncode({
            'type': 'meta',
            'payloadId': payloadId,
            'name': f.name,
            'size': size,
          }),
        ),
      );
      await Nearby().sendBytesPayload(_connectedEndpointId!, metaBytes);

      if (mounted) {
        setState(() {
          _sentFiles.insert(0, '${f.name} (${_formatBytes(size)})');
        });
      }
    }
    _setStatus('اكتمل إرسال الملفات المختارة بنجاح!');
  }

  // ---------------- UI ----------------
  @override
  Widget build(BuildContext context) {
    final connected = _connectedEndpointId != null;

    return Scaffold(
      appBar: AppBar(
        backgroundColor: const Color(0xFF101D31),
        title: const Text(
          'SmartLink Offline',
          style: TextStyle(
            fontWeight: FontWeight.w800,
            color: Color(0xFF7DD3FC),
          ),
        ),
        actions: [
          if (connected || _isAdvertising || _isDiscovering)
            IconButton(
              onPressed: _stopAll,
              tooltip: 'إغلاق النقطة',
              icon: const Icon(Icons.power_settings_new, color: Color(0xFFFCA5A5)),
            ),
        ],
        bottom: TabBar(
          controller: _tabController,
          indicatorColor: const Color(0xFF0EA5E9),
          labelStyle: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15),
          tabs: const [
            Tab(icon: Icon(Icons.upload_rounded), text: 'أنا المرسِل'),
            Tab(icon: Icon(Icons.download_rounded), text: 'أنا المستقبِل'),
          ],
        ),
      ),
      body: Column(
        children: [
          _buildStatusBanner(connected),
          if (_isTransferring) _buildProgressBar(),
          Expanded(
            child: TabBarView(
              controller: _tabController,
              children: [
                _buildSenderTab(connected),
                _buildReceiverTab(connected),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildStatusBanner(bool connected) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.fromLTRB(14, 12, 14, 6),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: connected
            ? const Color(0xFF0F2E1E)
            : const Color(0xFF101D31),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: connected
              ? const Color(0xFF22C55E)
              : const Color(0xFF253B5C),
        ),
      ),
      child: Row(
        children: [
          Icon(
            connected ? Icons.wifi_tethering : Icons.wifi_off_rounded,
            color: connected ? const Color(0xFF86EFAC) : const Color(0xFF7DD3FC),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              _status,
              style: const TextStyle(fontSize: 13.5, height: 1.4),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildProgressBar() {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Expanded(
                child: Text(
                  _transferLabel,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 13, color: Color(0xFF93ABC9)),
                ),
              ),
              Text(
                '${(_progress * 100).round()}%',
                style: const TextStyle(
                  fontWeight: FontWeight.bold,
                  color: Color(0xFF7DD3FC),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          ClipRRect(
            borderRadius: BorderRadius.circular(8),
            child: LinearProgressIndicator(
              value: _progress,
              minHeight: 8,
              backgroundColor: const Color(0xFF162742),
              color: const Color(0xFF0EA5E9),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildSenderTab(bool connected) {
    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          color: const Color(0xFF101D31),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(16),
            side: const BorderSide(color: Color(0xFF253B5C)),
          ),
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text(
                  '١. إنشاء نقطة اتصال أوفلاين',
                  style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold),
                ),
                const SizedBox(height: 8),
                if (_roomCode != null)
                  Container(
                    padding: const EdgeInsets.symmetric(vertical: 14),
                    margin: const EdgeInsets.only(bottom: 12),
                    decoration: BoxDecoration(
                      color: const Color(0xFF08111E),
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: const Color(0xFF22C55E)),
                    ),
                    child: Text(
                      _roomCode!,
                      textAlign: TextAlign.center,
                      textDirection: TextDirection.ltr,
                      style: const TextStyle(
                        fontSize: 34,
                        letterSpacing: 10,
                        fontWeight: FontWeight.w900,
                        color: Color(0xFF86EFAC),
                      ),
                    ),
                  ),
                FilledButton.icon(
                  onPressed: _isAdvertising ? null : _startSenderPoint,
                  icon: const Icon(Icons.radar_rounded),
                  label: Text(
                    _isAdvertising
                        ? 'النقطة مفتوحة... بانتظار المستقبِل'
                        : 'إنشاء رمز ربط جديد',
                  ),
                ),
                const SizedBox(height: 12),
                FilledButton.tonalIcon(
                  onPressed: connected ? _pickAndSendFiles : null,
                  icon: const Icon(Icons.photo_library_rounded),
                  label: const Text('اختيار صور أو ملفات وإرسالها الآن'),
                ),
              ],
            ),
          ),
        ),
        if (_sentFiles.isNotEmpty) ...[
          const SizedBox(height: 14),
          const Text(
            'الملفات المُرسَلة',
            style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: Color(0xFFBAE6FD)),
          ),
          const SizedBox(height: 8),
          for (final item in _sentFiles)
            Card(
              color: const Color(0xFF101D31),
              child: ListTile(
                leading: const Icon(Icons.check_circle, color: Color(0xFF22C55E)),
                title: Text(item, style: const TextStyle(fontSize: 14)),
              ),
            ),
        ],
      ],
    );
  }

  Widget _buildReceiverTab(bool connected) {
    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          color: const Color(0xFF101D31),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(16),
            side: const BorderSide(color: Color(0xFF253B5C)),
          ),
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text(
                  '٢. الدخول برمز المرسِل',
                  style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold),
                ),
                const SizedBox(height: 10),
                TextField(
                  controller: _codeController,
                  keyboardType: TextInputType.number,
                  maxLength: 6,
                  textAlign: TextAlign.center,
                  textDirection: TextDirection.ltr,
                  style: const TextStyle(
                    fontSize: 26,
                    letterSpacing: 8,
                    fontWeight: FontWeight.bold,
                  ),
                  decoration: InputDecoration(
                    hintText: '482910',
                    counterText: '',
                    filled: true,
                    fillColor: const Color(0xFF08111E),
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(12),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                FilledButton.icon(
                  onPressed: (_isDiscovering || connected)
                      ? null
                      : _startReceiverSearch,
                  icon: const Icon(Icons.link_rounded),
                  label: Text(
                    connected
                        ? 'متصل بـ ${_connectedPeerName ?? 'المرسِل'}'
                        : (_isDiscovering
                            ? 'جاري البحث عن الرمز...'
                            : 'ربط النقطة الآن'),
                  ),
                ),
              ],
            ),
          ),
        ),
        if (_receivedFiles.isNotEmpty) ...[
          const SizedBox(height: 14),
          const Text(
            'الملفات والصور المستلَمة',
            style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: Color(0xFFBAE6FD)),
          ),
          const SizedBox(height: 8),
          for (final item in _receivedFiles)
            Card(
              color: const Color(0xFF101D31),
              clipBehavior: Clip.antiAlias,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (item.isImage)
                    Image.file(
                      File(item.path),
                      height: 180,
                      fit: BoxFit.cover,
                    ),
                  ListTile(
                    leading: Icon(
                      item.isImage ? Icons.image : Icons.insert_drive_file,
                      color: const Color(0xFF7DD3FC),
                    ),
                    title: Text(item.name, style: const TextStyle(fontWeight: FontWeight.bold)),
                    subtitle: Text(
                      '${_formatBytes(item.size)}\nمحفوظ في: SmartLink_Received',
                      style: const TextStyle(fontSize: 12, color: Color(0xFF93ABC9)),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ],
    );
  }
}
