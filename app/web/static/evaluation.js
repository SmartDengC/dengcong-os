export const formatRate = (rate) => rate && rate.value !== null
  ? String((100 * rate.value).toFixed(1)) + "%（" + rate.numerator + "/" + rate.denominator + "）"
  : "未评估" + (rate ? "（" + rate.numerator + "/" + rate.denominator + "）" : "");
