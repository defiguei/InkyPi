import fnmatch
import json
import logging

from utils.image_utils import resize_image, change_orientation, apply_image_enhancement
from display.mock_display import MockDisplay
from display.eink_palette import DEFAULT_STRENGTH, panel_for, reduce_colors

logger = logging.getLogger(__name__)

# Try to import hardware displays, but don't fail if they're not available
try:
    from display.inky_display import InkyDisplay
except ImportError:
    logger.info("Inky display not available, hardware support disabled")

try:
    from display.waveshare_display import WaveshareDisplay
except ImportError:
    logger.info("Waveshare display not available, hardware support disabled")

class DisplayManager:

    """Manages the display and rendering of images."""

    def __init__(self, device_config):

        """
        Initializes the display manager and selects the correct display type 
        based on the configuration.

        Args:
            device_config (object): Configuration object containing display settings.

        Raises:
            ValueError: If an unsupported display type is specified.
        """
        
        self.device_config = device_config
     
        display_type = device_config.get_config("display_type", default="inky")

        if display_type == "mock":
            self.display = MockDisplay(device_config)
        elif display_type == "inky":
            self.display = InkyDisplay(device_config)
        elif fnmatch.fnmatch(display_type, "epd*in*"):  
            # derived from waveshare epd - we assume here that will be consistent
            # otherwise we will have to enshring the manufacturer in the 
            # display_type and then have a display_model parameter.  Will leave
            # that for future use if the need arises.
            #
            # see https://github.com/waveshareteam/e-Paper
            self.display = WaveshareDisplay(device_config)
        else:
            raise ValueError(f"Unsupported display type: {display_type}")

    def display_image(self, image, image_settings=[]):
        
        """
        Delegates image rendering to the appropriate display instance.

        Args:
            image (PIL.Image): The image to be displayed.
            image_settings (list, optional): List of settings to modify image rendering.

        Raises:
            ValueError: If no valid display instance is found.
        """

        if not hasattr(self, "display"):
            raise ValueError("No valid display instance initialized.")
        
        # Save the image
        logger.info(f"Saving image to {self.device_config.current_image_file}")
        image.save(self.device_config.current_image_file)

        image = self._prepare(image, image_settings, self.device_config.get_config("image_settings"))

        # Pass to the concrete instance to render to the device.
        self.display.display_image(image, image_settings)

    def _prepare(self, image, image_settings, enhancement):
        # Resize and adjust orientation
        image = change_orientation(image, self.device_config.get_config("orientation"))
        image = resize_image(image, self.device_config.get_resolution(), image_settings)
        if self.device_config.get_config("inverted_image"): image = image.rotate(180)
        return apply_image_enhancement(image, enhancement)

    def preview_image(self, image, enhancement, color_strength=None, panel_type=None):
        """Simulate what the panel will show (InkyPi fork), in the frame's own orientation.

        `panel_type` overrides the configured display type (e.g. to preview on a dev machine).
        """
        image = self._prepare(image, [], enhancement)
        panel = panel_for(panel_type or self.device_config.get_config("display_type"))
        if panel:
            if color_strength is None:
                color_strength = self.device_config.get_config("eink_color_strength", default=DEFAULT_STRENGTH)
            image = reduce_colors(image, panel, color_strength, preview=True)
        # undo the rotation applied for the hardware so the preview reads the right way up
        if self.device_config.get_config("inverted_image"): image = image.rotate(180)
        if self.device_config.get_config("orientation") == "vertical": image = image.rotate(-90, expand=True)
        return image