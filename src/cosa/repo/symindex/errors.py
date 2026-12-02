"""
Exceptions shared by the symbol-index package and its language extractors.
"""


class DependencyMissing( Exception ):
    """
    A tool the indexer needs is not available on this host (node, typescript, dart, analyzer).

    Requires:
        - what is a short name of the missing tool
    Ensures:
        - str( exc ) names the tool and the reason
        - exc.what carries the tool name so callers can map it to a cause code
    """

    def __init__( self, what, detail="" ):
        """
        Build the error naming the missing tool, with an optional reason.

        Ensures:
            - the message is "<what> is missing", followed by ": <detail>" when detail is given
            - what is kept as an attribute
        """
        super().__init__( f"{what} is missing" + ( f": {detail}" if detail else "" ) )
        self.what = what


class StaleExtractorLogic( Exception ):
    """
    The process loaded older extractor code than the code on disk, so it must not build.

    An index it built would be made by the old code.

    Requires:
        - loaded and on_disk are the extractor-logic ids of the loaded code and of the code on disk
    Ensures:
        - str( exc ) names both ids and says to restart the process before it builds
        - exc.loaded and exc.on_disk carry the two ids
    """

    def __init__( self, loaded, on_disk ):
        """
        Build the error naming both extractor-logic ids.

        Ensures:
            - the message names both ids and tells the reader to restart the process, a seat's tool server for example
        """
        super().__init__( f"this process loaded extractor logic x{loaded}, but the code on disk is x{on_disk}; "
                          "restart it (for a seat, its tool server) before it builds, or it would publish an index made by the old code" )
        self.loaded  = loaded
        self.on_disk = on_disk
