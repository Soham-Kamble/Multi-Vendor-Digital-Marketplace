const form = document.querySelector('[data-listing-form]');
const imageField = form.elements.image;
const preview = form.querySelector('.form-preview');
const original = preview.getAttribute('src');
let previewUrl;

imageField.addEventListener('change', () => {
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  const file = imageField.files[0];
  previewUrl = file ? URL.createObjectURL(file) : null;
  const source = previewUrl || original;
  if (source) preview.src = source;
  else preview.removeAttribute('src');
  preview.hidden = !source;
});
