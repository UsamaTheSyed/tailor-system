// Hosting-specific copy and expired-session handling; offline UI remains unchanged.
const localApi = api;
api = async function(path, data) {
  try { return await localApi(path, data); }
  catch (error) {
    if (error.message.includes('session expired')) window.location.assign('/login');
    throw error;
  }
};
const localNavigate = navigate;
navigate = function() {
  localNavigate();
  $('#offline-label').textContent = tr('Private online workspace','نجی آن لائن نظام');
  if(currentPage==='settings') {
    const body=$('#main');
    const replacements=[
      ['Your database lives on this computer.','Your database is saved on your private server.'],
      ['ڈیٹا اسی کمپیوٹر میں ہے۔','ڈیٹا آپ کے نجی سرور پر محفوظ ہے۔'],
      ['Your data stays here','Your private online shop'],
      ['آپ کا ڈیٹا یہیں رہتا ہے','آپ کی نجی آن لائن دکان'],
      ['Daily work and printing need no internet. WhatsApp opens a message for you to review and send when connected.','This Render version requires internet. Your offline installation has a separate database.'],
      ['روزانہ کے کام اور پرنٹ کے لیے انٹرنیٹ نہیں چاہیے۔ واٹس ایپ پر پیغام دیکھ کر بھیجنے کے لیے انٹرنیٹ ضروری ہے۔','Render ورژن کے لیے انٹرنیٹ ضروری ہے۔ آف لائن ایپ کا ڈیٹا الگ ہے۔'],
      ['Copy the backup to a USB drive regularly. To restore: close the app and run Restore Backup.cmd. It keeps a safety copy before restoring.','Download regular backups. Restore Backup.cmd can restore these into the offline app. Server recovery requires restoring the database on the persistent disk.'],
      ['بیک اپ باقاعدگی سے یو ایس بی میں رکھیں۔ بحالی کے لیے ایپ بند کریں اور Restore Backup.cmd چلائیں۔ پہلے موجودہ ڈیٹا کی حفاظتی نقل بنے گی۔','بیک اپ باقاعدگی سے محفوظ کریں۔ Restore Backup.cmd سے آف لائن ایپ میں بحالی ممکن ہے۔ سرور کی بحالی کے لیے مستقل ڈسک پر ڈیٹابیس بحال کرنا ہو گا۔']
    ];
    // Replace text nodes only so form handlers and input values stay intact.
    const walker=document.createTreeWalker(body,NodeFilter.SHOW_TEXT);
    while(walker.nextNode())for(const [a,b] of replacements)walker.currentNode.nodeValue=walker.currentNode.nodeValue.replace(a,b);
  }
};
if(db)navigate();
