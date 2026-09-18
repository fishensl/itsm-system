"""Command-sheet field and capture category registry."""
CAPTURE_CATEGORIES = {'config': '配置', 'inspection_status': '状态巡检',
                      'routing': '路由', 'interface_status': '接口状态'}
PROFILE_TEXT_FIELDS = (
    {'key': 'name', 'label': '命令单名称', 'max': 128},
    {'key': 'vendor', 'label': '厂商', 'max': 64},
    {'key': 'model', 'label': '适用型号', 'max': 128},
    {'key': 'firmware', 'label': '适用固件版本', 'max': 128},
    {'key': 'manual_source', 'label': '设备手册来源及章节', 'max': 500},
    {'key': 'validation_note', 'label': '实机验证型号、版本、日期及结果', 'max': 1000},
)
