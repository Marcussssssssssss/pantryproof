package com.pantryproof.embedded;

import android.content.Context;
import android.util.Base64;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.util.concurrent.Callable;

/** Runs the packaged receipt method in the application's Python interpreter. */
public final class EmbeddedReceiptReview implements AutoCloseable {
    private final PyObject runtime;

    public EmbeddedReceiptReview(Context context, byte[] profile, byte[] resources, byte[] terminology) {
        this(context, profile, resources, terminology, false);
    }

    public EmbeddedReceiptReview(Context context, byte[] profile, byte[] resources, byte[] terminology,
                                 boolean frozenVerification) {
        synchronized (Python.class) {
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(context.getApplicationContext()));
            }
        }
        String moduleName = frozenVerification ? "pantryproof_frozen_verification" : "pipeline.on_device_receipt";
        try (PyObject module = Python.getInstance().getModule(moduleName);
             PyObject runtimeType = module.get("ReceiptReviewRuntime")) {
            runtime = runtimeType.callAttr("from_base64", encode(profile), encode(resources), encode(terminology));
        }
    }

    public byte[] process(byte[] png, String requestId, String imageId, String recognition,
                          Callable<Boolean> cancelled, long budgetMs) {
        try (PyObject result = runtime.callAttr("process_base64", encode(png), requestId,
                imageId, recognition, new CancellationSignal(cancelled), budgetMs)) {
            return result.toJava(byte[].class);
        }
    }

    public static final class CancellationSignal {
        private final Callable<Boolean> cancelled;

        private CancellationSignal(Callable<Boolean> cancelled) {
            this.cancelled = cancelled;
        }

        public boolean get() throws Exception {
            return cancelled.call();
        }
    }

    @Override
    public void close() {
        runtime.close();
    }

    private static String encode(byte[] data) {
        return Base64.encodeToString(data, Base64.NO_WRAP);
    }
}
