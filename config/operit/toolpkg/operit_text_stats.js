function main(args) {
  var text = String((args && args.text) || '');
  var chars = text.length;
  var lines = text ? text.split(/\r?\n/).length : 0;
  var words = text.toLowerCase().match(/[a-z0-9_]+|[\u4e00-\u9fff]{2,4}/g) || [];
  var freq = {};
  words.forEach(function (w) { freq[w] = (freq[w] || 0) + 1; });
  var top = Object.keys(freq).sort(function (a, b) { return freq[b] - freq[a]; }).slice(0, 5)
    .map(function (w) { return { word: w, count: freq[w] }; });
  return { chars: chars, lines: lines, top: top };
}
