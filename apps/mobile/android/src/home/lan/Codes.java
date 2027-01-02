package home.lan;

import android.content.ContentResolver;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.LuminanceSource;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.io.IOException;
import java.io.InputStream;

final class Codes {
    static Identity read(LuminanceSource source) {
        try {
            return Identity.parse(new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(source))).getText());
        } catch (ReaderException | RuntimeException invalid) {
            return null;
        }
    }

    static Identity image(ContentResolver resolver, Uri uri) {
        if (uri == null || !"content".equals(uri.getScheme())) return null;
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        try {
            try (InputStream input = resolver.openInputStream(uri)) {
                BitmapFactory.decodeStream(input, null, options);
            }
            if (options.outWidth < 1 || options.outHeight < 1 ||
                    Math.max(options.outWidth, options.outHeight) > 24000) return null;
            options.inJustDecodeBounds = false;
            options.inSampleSize = 1;
            while (Math.max(options.outWidth, options.outHeight) / options.inSampleSize > 1800)
                options.inSampleSize *= 2;
            try (InputStream input = resolver.openInputStream(uri)) {
                Bitmap image = BitmapFactory.decodeStream(input, null, options);
                if (image == null) return null;
                int w = image.getWidth(), h = image.getHeight();
                int[] pixels = new int[w * h];
                image.getPixels(pixels, 0, w, 0, 0, w, h);
                image.recycle();
                return read(new RGBLuminanceSource(w, h, pixels));
            }
        } catch (IOException | RuntimeException invalid) { return null; }
    }

    private Codes() {}
}
