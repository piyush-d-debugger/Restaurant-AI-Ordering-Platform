/**
 * Local browser-only delivery address extractor from natural chat messages.
 * Never derives shipping details from AI responses and never submits payment.
 * Populated fields are suggestions for the customer to review before paying.
 */
const labels = '(?:full\\s*name|name|phone\\s*number|phone|mobile\\s*number|mobile|address|shipping\\s*address|delivery\\s*address|city|state|pin\\s*code|pincode|pin|postal\\s*code)';
const fieldNames = {
  'full name': 'name', name: 'name',
  'phone number': 'phone', phone: 'phone',
  'mobile number': 'phone', mobile: 'phone',
  'shipping address': 'address', 'delivery address': 'address', address: 'address',
  city: 'city', state: 'state',
  'pin code': 'pincode', pincode: 'pincode', pin: 'pincode', 'postal code': 'pincode'
};

const normalizeLabel = v => v.toLowerCase().replace(/\s+/g, ' ').trim();
const clean = value => String(value || '').replace(/\s+/g, ' ').replace(/^[,:;\s]+|[.;\s]+$/g, '').trim();
const validPin = v => /^[1-9][0-9]{5}$/.test(v);
const validPhone = v => {
  const digits = v.replace(/\D/g, '');
  return digits.length === 10 || (digits.length === 12 && digits.startsWith('91'));
};

function put(out, key, value) {
  const v = clean(value);
  if (!v || v.length > 240) return;
  if (key === 'phone' && !validPhone(v)) return;
  if (key === 'pincode' && !validPin(v)) return;
  if (key === 'name' && (v.length < 2 || v.length > 120 || /\d{5,}/.test(v))) return;
  if ((key === 'city' || key === 'state') && (v.length < 2 || v.length > 80)) return;
  if (!out[key]) out[key] = v;
}

export function parseShippingMessage(input) {
  const text = String(input || '').trim();
  if (!text || text.length > 2000) return {};
  const result = {};

  const named = new RegExp(
    `(?:^|[,;\\n])\\s*(?:my\\s+)?(${labels})\\s*(?::|=|\\bis\\b)\\s*([\\s\\S]*?)(?=(?:[,;\\n]\\s*(?:my\\s+)?${labels}\\s*(?::|=|\\bis\\b))|$)`,
    'gi'
  );
  for (const match of text.matchAll(named)) {
    put(result, fieldNames[normalizeLabel(match[1])], match[2]);
  }

  if (!result.name) {
    const name = text.match(/\b(?:my\s+name\s+is|i\s+am)\s+([a-z][a-z .'-]{1,80}?)(?=\s*[,;.\n]|\s+(?:and\s+)?(?:my\s+)?(?:mobile|phone|number|deliver|ship|address)\b|$)/i);
    if (name) put(result, 'name', name[1]);
  }
  if (!result.phone) {
    const match = text.match(/\b(?:my\s+)?(?:mobile|phone|contact|number)(?:\s+(?:number|no))?\s*(?::|=|is)?\s*(\+?91[\s-]?)?([6-9]\d{9})\b/i);
    if (match) put(result, 'phone', (match[1] || '') + match[2]);
  }
  if (!result.pincode) {
    const pin = text.match(/\b(?:pin\s*code|pincode|postal\s*code|pin)\s*(?:is|:|=)?\s*([1-9]\d{5})\b/i);
    if (pin) put(result, 'pincode', pin[1]);
  }

  const delivery = text.match(/\b(?:deliver\s+(?:it\s+)?to|ship\s+(?:it\s+)?to|send\s+(?:it\s+)?to|delivery\s+address\s*(?:is|:)|shipping\s+address\s*(?:is|:)|address\s+is)\s*[:,-]?\s*([^\n;]+)/i);
  if (delivery) {
    const segments = delivery[1].split(',').map(clean).filter(Boolean);
    if (segments.length) {
      const last = segments[segments.length - 1];
      const p = last.match(/^([1-9]\d{5})(?:\b|$)/);
      if (p) { put(result, 'pincode', p[1]); segments.pop(); }
      if (segments.length >= 3) {
        if (!result.state) put(result, 'state', segments.pop());
        if (!result.city) put(result, 'city', segments.pop());
      }
      if (!result.address && segments.length) put(result, 'address', segments.join(', '));
    }
  }

  // Comma-separated one-line fallback (only when a valid pincode or 10-digit mobile is present)
  if (Object.keys(result).length < 3 && (text.includes(',') || text.includes('\n'))) {
    let work = text;
    if (result.pincode) work = work.replace(result.pincode, ' ');
    else {
      const pm = work.match(/\b([1-9]\d{5})\b/);
      if (pm) { put(result, 'pincode', pm[1]); work = work.replace(pm[0], ' '); }
    }
    if (result.phone) work = work.replace(result.phone, ' ');
    else {
      const phm = work.match(/(?:\+?91[\s-]?)?([6-9]\d{9})\b/);
      if (phm) { put(result, 'phone', phm[1]); work = work.replace(phm[0], ' '); }
    }
    if (!result.pincode && !result.phone) {
      return result;
    }
    const parts = work.split(/[,|\n]/).map(clean).filter(Boolean);
    if (!result.name && parts.length >= 2) {
      const first = parts[0];
      if (/^[a-z .'-]{2,40}$/i.test(first) && !/\b(flat|house|no|street|road|rd|lane|nagar|sector|colony|apt|apartment|floor)\b/i.test(first)) {
        put(result, 'name', parts.shift());
      }
    }
    if (!result.state && parts.length >= 2 && /^[a-z\s]{2,40}$/i.test(parts[parts.length - 1])) {
      put(result, 'state', parts.pop());
    }
    if (!result.city && parts.length >= 2 && /^[a-z][a-z .'-]{1,40}$/i.test(parts[parts.length - 1])) {
      put(result, 'city', parts.pop());
    }
    if (!result.address && parts.length) {
      put(result, 'address', parts.join(', '));
    }
  }
  return result;
}
