(function () {
    "use strict";

    const vapidPublicKey = document.querySelector("meta[name='vapid-public-key']")?.content || "";

    function urlBase64ToUint8Array(base64String) {
        const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
        const base64 = (base64String + padding)
            .replace(/\-/g, "+")
            .replace(/_/g, "/");
        const rawData = atob(base64);
        const outputArray = new Uint8Array(rawData.length);
        for (let i = 0; i < rawData.length; ++i) {
            outputArray[i] = rawData.charCodeAt(i);
        }
        return outputArray;
    }

    function isIOSSafari() {
        const ua = navigator.userAgent;
        return /iP(hone|od|ad)/.test(ua) && /Safari/.test(ua) && !/CriOS/.test(ua) && !/FxiOS/.test(ua);
    }

    function isPWAMode() {
        return window.navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
    }

    function getCsrfToken() {
        // 本项目没有 CSRF token；如后续开启 CSRF 保护，可在此统一处理。
        return "";
    }

    function postJSON(url, body) {
        return fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
    }

    function postForm(url, body) {
        const form = new URLSearchParams();
        for (const [key, value] of Object.entries(body)) {
            form.append(key, value);
        }
        return fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/x-www-form-urlencoded" },
            body: form,
        });
    }

    async function subscribe(registration) {
        if (!vapidPublicKey) {
            alert("VAPID 公钥未配置，无法订阅推送通知。");
            return null;
        }

        const subscription = await registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: urlBase64ToUint8Array(vapidPublicKey),
        });

        const json = subscription.toJSON();
        const deviceName = navigator.userAgentData?.platform || navigator.platform || "未知设备";

        await postJSON("/api/notifications/subscribe", {
            endpoint: json.endpoint,
            p256dh: json.keys.p256dh,
            auth: json.keys.auth,
            device_name: deviceName,
        });

        return subscription;
    }

    async function unsubscribe(registration) {
        const subscription = await registration.pushManager.getSubscription();
        if (subscription) {
            const json = subscription.toJSON();
            await subscription.unsubscribe();
            await postForm("/api/notifications/unsubscribe", { endpoint: json.endpoint });
        }
    }

    function updateBellUI(isSubscribed, iosNeedInstall) {
        const bell = document.getElementById("notification-bell");
        const hint = document.getElementById("notification-hint");
        if (!bell) return;

        if (iosNeedInstall) {
            bell.innerHTML = "🔔";
            bell.title = "iPhone 用户请先添加到主屏幕";
            bell.classList.add("text-warning");
            if (hint) {
                hint.textContent = "iPhone 用户请先：Safari → 分享 → 添加到主屏幕";
                hint.classList.remove("d-none");
            }
            return;
        }

        if (isSubscribed) {
            bell.innerHTML = "🔔";
            bell.title = "通知已开启";
            bell.classList.remove("text-warning", "text-muted");
            bell.classList.add("text-white");
            if (hint) {
                hint.textContent = "通知已开启";
                hint.classList.add("d-none");
            }
        } else {
            bell.innerHTML = "🔕";
            bell.title = "开启通知";
            bell.classList.remove("text-white");
            bell.classList.add("text-muted");
            if (hint) {
                hint.textContent = "开启通知";
                hint.classList.add("d-none");
            }
        }
    }

    async function init() {
        const bell = document.getElementById("notification-bell");
        if (!bell) return;

        if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
            bell.title = "当前浏览器不支持 Web Push";
            bell.classList.add("text-muted");
            return;
        }

        const ios = isIOSSafari();
        const pwa = isPWAMode();
        if (ios && !pwa) {
            updateBellUI(false, true);
            bell.addEventListener("click", () => {
                alert("iPhone 用户需要先把本网站添加到主屏幕，然后从主屏幕图标打开，才能开启通知。\n\n操作：Safari → 分享按钮 → 添加到主屏幕");
            });
            return;
        }

        let registration;
        try {
            registration = await navigator.serviceWorker.register("/service-worker.js", { scope: "/" });
        } catch (err) {
            console.error("Service Worker 注册失败", err);
            bell.title = "通知注册失败";
            return;
        }

        const subscription = await registration.pushManager.getSubscription();
        updateBellUI(!!subscription, false);

        bell.addEventListener("click", async () => {
            const current = await registration.pushManager.getSubscription();
            try {
                if (current) {
                    await unsubscribe(registration);
                    updateBellUI(false, false);
                } else {
                    const permission = await Notification.requestPermission();
                    if (permission !== "granted") {
                        alert("需要通知权限才能接收推送。");
                        return;
                    }
                    await subscribe(registration);
                    updateBellUI(true, false);
                }
            } catch (err) {
                console.error("通知操作失败", err);
                alert("操作失败，请检查控制台日志。");
            }
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
