"""Email notifications: settings, message format, senders and delivery.

Events are recorded in the ``event`` table by whatever noticed something
(:func:`s365b.core.events.emit`). A periodic worker task then delivers
pending events (:func:`s365b.notify.delivery.deliver_pending`), so a mail
problem never fails a backup and every event stays visible in the UI.
"""
