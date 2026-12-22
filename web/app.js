// Legacy token transport; all job UI behavior is shared with Google mode.
(() => {
  'use strict';
  const readInternalToken = () => {
    try { return (sessionStorage.getItem('anyflip-access-token') || '').trim(); } catch { return ''; }
  };

  async function request(path, options = {}) {
    const headers = { ...options.headers, Authorization: 'Bearer '+readInternalToken() };
    const response = await fetch(path, { ...options, headers, cache: 'no-store' });
    if (!response.ok) {
      if (response.status === 401) {
        const error = new Error('กรุณาเข้าสู่ระบบอีกครั้ง');
        error.authExpired = true;
        throw error;
      }
      if (response.status === 400 && options.method === "POST" && (path === "/api/jobs" || path === "/api/jobs/batch")) {
        throw new Error('ลิงก์นี้ไม่ใช่ลิงก์หนังสือ AnyFlip ลองคัดลอกจากหน้าที่เปิดอ่านหนังสืออีกครั้ง');
      }
      throw new Error(response.status === 429
        ? 'มีคนดาวน์โหลดพร้อมกันมาก กรุณาลองใหม่อีกสักครู่'
        : 'ทำรายการไม่สำเร็จ ลองใหม่อีกครั้ง หากยังไม่ได้ ให้แจ้งผู้ดูแลพร้อมรหัสรายการ (ถ้ามี)');
    }
    return response;
  }
  function persistToken() {
    const token = readInternalToken();
    if (token.length < 16) throw new Error('กรุณาเข้าสู่ระบบอีกครั้ง');
  }
  window.AnyflipWorkspace.start({
    request,
    canLoadHistory: () => Boolean(readInternalToken()),
    beforeBatch: persistToken,
    beforeCreate: persistToken,
  });
})();
